---
name: unraid-ops
description: 從 devbox 以受限 SSH（`ssh unraid-ops <動作>`）操作 Unraid 主機：查容器與 GPU 狀態、讀 gasper／llamacpp／homeassistant 容器 log、重啟 llama.cpp 與跑 smoke test。白名單 gate 擋下其他指令並記進 syslog；root 的 `ssh unraid` 只在 gate 沒有該動作時、經使用者同意才用。Use when an agent needs to check, debug, or restart services on the Unraid host (czserver) from the devbox container. Triggers on：Unraid、czserver、unraid-ops、ssh unraid、docker logs、llamacpp、llama.cpp 重啟、nvidia-smi、GASper test／prod 狀態、devbox-gate。
---

# Unraid Ops（受限 gate）

devbox 對 Unraid 主機的日常操作走專用 key 與白名單 gate，不用 root shell。
目的是讓任何 agent 能查狀態、讀 log、重啟推論服務，但無法隨手執行任意 root 指令。

## 怎麼連

```bash
ssh unraid-ops <動作>
```

- `~/.ssh/config` 的 `Host unraid-ops` 使用 `~/.ssh/id_devbox_ops`（`IdentitiesOnly yes`）。
- Unraid 端 `authorized_keys` 對這把 key 設了 `from="172.21.0.2",restrict,command="bash /boot/config/bin/devbox-gate"`：
  只接受 devbox 的 IP、沒有 PTY／port forwarding，client 送的指令只會交給 gate 判斷。
- 不需要也不能加 `-t`、`-L`、`-N` 或 shell 語法（`;`、`&&`、`$(...)`、管線）；這些整串都會被拒絕。要過濾輸出，在 devbox 這端接管線：
  `ssh unraid-ops logs llamacpp 500 | grep -i error`。

## 可用動作

| 動作 | 作用 |
|---|---|
| `status` | uptime、`docker ps`、`nvidia-smi`（名稱、驅動、VRAM、使用率、溫度）、GASper test（:3011）／prod（:3012）ready 檢查、llama.cpp `/health` |
| `logs <gasper\|gasper-prod\|llamacpp\|devbox\|homeassistant> [行數]` | `docker logs --tail`，行數預設 200、最多 4 位數 |
| `llamacpp restart` | `docker compose restart llamacpp` |
| `llamacpp smoke` | 跑 `/mnt/cache/appdata/llamacpp/postboot-check.sh`：驅動、容器、chat 與 embedding smoke test |

被拒絕時 gate 回 exit code 2，stderr 會列出允許的動作。

## 規則

1. 先用 `unraid-ops`。動作清單沒有你要的操作時，**不要**改用 `ssh unraid`（root）繞過，也不要用其他工具或拆成小步驟達成同一件事。
   先告訴使用者缺哪個動作、為什麼需要，由使用者決定：加進 gate，或由使用者授權這一次用 root。
2. 新增動作只能加在白名單（`case` 分支），參數要逐一驗證（固定字串或正規表示式），不要寫黑名單，也不要 `eval` 或把參數交給 shell 解析。
   - 正本：GASper repo `tools/unraid/devbox-gate.sh`。
   - 部署：`scp` 到 Unraid 的 `/boot/config/bin/devbox-gate`（這一步需要 root，先徵得使用者同意）。
   - 改完用 `bash -n` 檢查語法，並實測一個允許與一個應被拒絕的指令。
3. prod 相關的寫入動作（部署、改設定、重啟 prod 容器）即使加進 gate，也要求使用者先同意，且 gate 端要有 `--confirm` 之類的明確參數。
4. 不讀取或印出 `.env`、`secrets/`、`private/` 的內容；需要比對機密時只比雜湊。

## 稽核與排錯

- 每次呼叫與每次拒絕都記在 Unraid syslog，tag 為 `devbox-gate`：`ssh unraid-ops` 無法查 syslog，需要時請使用者執行 `grep devbox-gate /var/log/syslog`。
- `Permission denied (publickey)`：先確認 devbox IP 仍是 172.21.0.2（devbox compose 已固定）；若網段改了，`authorized_keys` 的 `from=` 也要改。
- Unraid 的 `/root/.ssh` 是指向 `/boot/config/ssh/root` 的連結，`/root`、`/etc` 開機時會重建；gate 與 key 都要放在 `/boot/config` 才會保留。`/boot` 是 FAT，所以 `command=` 用 `bash <路徑>` 呼叫。
