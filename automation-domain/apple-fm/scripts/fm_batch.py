#!/usr/bin/env python3
"""Apple Foundation Models CLI (`fm`) 批次推論與長文分段工具。

零外部依賴（僅使用 Python 3 標準庫），封裝 Agent 呼叫 `/usr/bin/fm` 的安全實務：
- 自動事前驗證 `fm available` 與非沙盒推論狀態
- 以 `fm count-tokens` 檢查 token 預算，超長純文字可自動依段落切塊並匯總
- 支援批次文字檔（`--files`）或圖片檔（`--images`），搭配 `--schema`、`--tool`、`--use-case`
- 支援輕度並行（預設 2 路），輸出純淨 JSONL 供後續管線直接解析

注意：執行本腳本時需具備呼叫 macOS ModelManagerServices XPC 的權限（非沙盒環境）。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# 8,192 總視窗扣掉預設 framing 與輸出餘裕的安全輸入上限
DEFAULT_MAX_INPUT_TOKENS = 6000


def run_fm(args: list[str], stdin_text: str | None = None, timeout: int = 120) -> dict[str, Any]:
    """呼叫 `/usr/bin/fm` 並回傳標準化執行結果。"""
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            ["fm", *args],
            input=stdin_text,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
            "elapsed_s": round(time.perf_counter() - t0, 3),
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "returncode": 124,
            "stdout": "",
            "stderr": f"fm command timed out after {timeout}s",
            "elapsed_s": round(time.perf_counter() - t0, 3),
        }


def check_environment() -> None:
    """檢查 `fm` 存在、模型可用，且未遭沙盒擋掉 XPC。"""
    if not shutil.which("fm"):
        sys.exit("錯誤：找不到 `fm` 指令（僅支援 macOS 27+ Apple Foundation Models CLI）。")

    avail = run_fm(["available"], timeout=15)
    if not avail["ok"]:
        sys.exit(f"錯誤：`fm available` 失敗（rc={avail['returncode']}）：{avail['stderr']}")

    # 用最小計數呼叫驗證 Mach XPC 未被沙盒阻擋（error 1008）
    probe = run_fm(["count-tokens", "-q", "ping"], timeout=15)
    if not probe["ok"]:
        hint = ""
        if "1008" in probe["stderr"]:
            hint = "\n提示：ModelManagerError 1008 通常表示目前處於沙盒環境，請改以非沙盒權限執行。"
        elif probe["returncode"] == 69:
            hint = "\n提示：尚未同意 Apple Foundation Models CLI 條款，請執行 `sudo fm license`。"
        sys.exit(f"錯誤：`fm` 無法連線端側模型：{probe['stderr']}{hint}")


def count_tokens(text: str, instructions: str | None = None) -> int:
    """以 `fm count-tokens -q` 取得精確 token 數。"""
    args = ["count-tokens", "-q"]
    if instructions:
        args.extend(["-i", instructions])
    args.append(text)
    res = run_fm(args, timeout=30)
    if not res["ok"] or not res["stdout"].isdigit():
        raise RuntimeError(f"count-tokens 失敗：{res['stderr'] or res['stdout']}")
    return int(res["stdout"])


def split_text_by_tokens(text: str, max_tokens: int, instructions: str | None = None) -> list[str]:
    """將超過上限的純文字優先依段落／行切分為安全 token 預算內的區塊。"""
    if count_tokens(text, instructions) <= max_tokens:
        return [text]

    paragraphs = [p for p in text.split("\n\n") if p.strip()]
    if len(paragraphs) <= 1:
        paragraphs = [line for line in text.splitlines() if line.strip()]

    chunks: list[str] = []
    buf: list[str] = []

    for para in paragraphs:
        candidate = "\n\n".join([*buf, para])
        if buf and count_tokens(candidate, instructions) > max_tokens:
            chunks.append("\n\n".join(buf))
            buf = [para]
        else:
            buf.append(para)

        # 單一段落本身就超長時，依字元比例硬切
        if len(buf) == 1 and count_tokens(buf[0], instructions) > max_tokens:
            raw = buf.pop()
            est_tok = count_tokens(raw, instructions)
            step = max(200, int(len(raw) * (max_tokens * 0.85) / max(1, est_tok)))
            for idx in range(0, len(raw), step):
                chunks.append(raw[idx : idx + step])

    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def build_respond_args(args: argparse.Namespace) -> list[str]:
    """組合 `fm respond` 共用旗標（固定不加 --verbose 以免汙染 stdout）。"""
    cmd = ["respond", "--no-stream"]
    if args.instructions:
        cmd.extend(["-i", args.instructions])
    if args.schema:
        cmd.extend(["--schema", args.schema])
    if args.use_case:
        cmd.extend(["--use-case", args.use_case])
    if args.guardrails:
        cmd.extend(["--guardrails", args.guardrails])
    if args.greedy:
        cmd.append("--greedy")
    for tool in args.tool or []:
        cmd.extend(["--tool", tool])
    return cmd


def parse_output(raw: str, expect_json: bool) -> Any:
    """若啟用 --schema 則嘗試解析為 JSON 物件，保留原始字串備援。"""
    if not expect_json:
        return raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def process_text_file(path: Path, args: argparse.Namespace) -> dict[str, Any]:
    """處理單一文字檔：檢查 token 預算，視需要自動切塊並呼叫 `fm respond`。"""
    content = path.read_text(encoding="utf-8", errors="replace")
    prefix = f"{args.prompt}\n\n" if args.prompt else ""
    full_input = f"{prefix}{content}"

    try:
        tokens = count_tokens(full_input, args.instructions)
    except RuntimeError as exc:
        return {"source": str(path), "ok": False, "error": str(exc)}

    if tokens > args.max_input_tokens and not args.auto_chunk:
        return {
            "source": str(path),
            "ok": False,
            "tokens": tokens,
            "error": (
                f"輸入達 {tokens} tokens，超過上限 {args.max_input_tokens}；"
                "請加上 --auto-chunk 自動分段，或改由主 Agent 處理。"
            ),
        }

    base_cmd = build_respond_args(args)
    if tokens <= args.max_input_tokens:
        res = run_fm([*base_cmd, full_input], timeout=args.timeout)
        return {
            "source": str(path),
            "ok": res["ok"],
            "tokens": tokens,
            "chunks": 1,
            "elapsed_s": res["elapsed_s"],
            "output": parse_output(res["stdout"], bool(args.schema)) if res["ok"] else None,
            "error": res["stderr"] if not res["ok"] else None,
        }

    # 自動分段處理：各段分別跑 fm，保留每段結果（不擅自合併破壞結構化輸出）
    prompt_budget = count_tokens(prefix, args.instructions) if prefix else 0
    chunk_budget = max(32, args.max_input_tokens - prompt_budget)
    chunks = split_text_by_tokens(content, chunk_budget, args.instructions)

    chunk_outputs: list[Any] = []
    total_elapsed = 0.0
    for idx, chunk in enumerate(chunks, 1):
        res = run_fm([*base_cmd, f"{prefix}{chunk}"], timeout=args.timeout)
        total_elapsed += res["elapsed_s"]
        if not res["ok"]:
            return {
                "source": str(path),
                "ok": False,
                "tokens": tokens,
                "chunks": len(chunks),
                "failed_chunk": idx,
                "elapsed_s": round(total_elapsed, 3),
                "error": res["stderr"],
            }
        chunk_outputs.append(parse_output(res["stdout"], bool(args.schema)))

    return {
        "source": str(path),
        "ok": True,
        "tokens": tokens,
        "chunks": len(chunks),
        "elapsed_s": round(total_elapsed, 3),
        "output": chunk_outputs,
        "error": None,
    }


def process_image_file(path: Path, args: argparse.Namespace) -> dict[str, Any]:
    """處理單一圖片檔（搭配視覺理解、--tool ocr 或 --tool barcode）。"""
    cmd = build_respond_args(args)
    cmd.extend(["--image", str(path)])
    if args.prompt:
        cmd.extend(["--text", args.prompt])
    res = run_fm(cmd, timeout=args.timeout)
    return {
        "source": str(path),
        "ok": res["ok"],
        "elapsed_s": res["elapsed_s"],
        "output": parse_output(res["stdout"], bool(args.schema)) if res["ok"] else None,
        "error": res["stderr"] if not res["ok"] else None,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="使用 macOS 內建 Apple Foundation Models CLI (`fm`) 批次處理文字檔或圖片，輸出 JSONL。"
    )
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--files", nargs="+", help="要處理的純文字／Markdown 檔案清單")
    group.add_argument("--images", nargs="+", help="要處理的圖片檔案清單")

    p.add_argument("-i", "--instructions", help="傳給 `fm respond -i` 的系統指示")
    p.add_argument("-p", "--prompt", help="附加於每個檔案前的任務提示詞（圖片模式對應 --text）")
    p.add_argument("--schema", help="Apple GenerationSchema 檔案路徑或 inline JSON 字串")
    p.add_argument("--use-case", choices=["general", "content-tagging"], help="指定 system model use-case")
    p.add_argument(
        "--guardrails",
        choices=["default", "permissive-content-transformations"],
        help="指定安全護欄層級",
    )
    p.add_argument("--tool", action="append", choices=["ocr", "barcode"], help="啟用內建圖片工具（可重複）")
    p.add_argument("-g", "--greedy", action="store_true", help="啟用貪婪採樣（確定性輸出）")
    p.add_argument(
        "--max-input-tokens",
        type=int,
        default=DEFAULT_MAX_INPUT_TOKENS,
        help=f"單次最大輸入 token 預算（預設 {DEFAULT_MAX_INPUT_TOKENS}，上限 8,192）",
    )
    p.add_argument("--auto-chunk", action="store_true", help="文字檔超過 token 預算時自動依段落切塊執行")
    p.add_argument("--workers", type=int, default=2, help="並行執行數（建議 1–3，預設 2）")
    p.add_argument("--timeout", type=int, default=120, help="單次 fm 呼叫逾時秒數（預設 120）")
    p.add_argument("-o", "--output", help="將 JSONL 結果寫入檔案（未指定則輸出至 stdout）")
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    check_environment()

    targets = [Path(p) for p in (args.files or args.images)]
    missing = [str(p) for p in targets if not p.is_file()]
    if missing:
        sys.exit(f"錯誤：找不到檔案：{', '.join(missing)}")

    worker_fn = process_text_file if args.files else process_image_file
    workers = max(1, min(args.workers, 4, len(targets)))

    results: list[dict[str, Any]] = []
    if workers == 1:
        results = [worker_fn(p, args) for p in targets]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(lambda p: worker_fn(p, args), targets))

    lines = [json.dumps(item, ensure_ascii=False) for item in results]
    rendered = "\n".join(lines) + ("\n" if lines else "")

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    return 0 if all(item.get("ok") for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
