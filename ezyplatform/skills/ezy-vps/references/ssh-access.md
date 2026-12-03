# Giving the AI SSH access to the VPS

Goal: this computer's key (`~/.ssh/ezyvps_<name>.pub`, printed by `connect` as `PUBLIC_KEY`) is added to the VPS user's `~/.ssh/authorized_keys`. The private key never leaves this computer. The user never types the VPS password into the chat, only into their provider's console or their own Terminal.

Explain it to the user in one or two sentences: "Để AI vào được VPS mà không cần mật khẩu, anh/chị thêm 'chìa khóa' của máy này vào VPS một lần. Chìa khóa chỉ nằm trên máy này; muốn thu hồi thì xóa dòng đó trên VPS."

## What to ask first

- The VPS IP address. It is in the provider's welcome email or the server list in their dashboard.
- The login user: usually `root`. Some providers (AWS, Oracle, some Ubuntu images) use `ubuntu`, which needs password-less sudo (AWS and Oracle already have it).
- The provider name, so you can pick the easiest method below.

## Method A: the provider panel (easiest, and works on a new VPS)

Most providers let you add an SSH key in the web dashboard. Give the user the `PUBLIC_KEY` line (one line starting with `ssh-ed25519`) and the steps:

| Provider | Where |
|---|---|
| DigitalOcean | Settings → Security → SSH Keys → Add SSH Key. For an existing droplet, use method B, or rebuild only if the user agrees (rebuilding erases the server). |
| Vultr | Account → SSH Keys → Add SSH Key. For an existing server, use method B. |
| Linode / Akamai | Profile → SSH Keys → Add a key. For an existing Linode, use method B. |
| Hetzner Cloud | Project → Security → SSH Keys → Add SSH key. For an existing server, use method B. |
| AWS Lightsail / EC2 | Lightsail: instance → Connect using SSH (browser), then method B. EC2: EC2 Instance Connect in the browser, then method B. |
| Vietnamese providers (Viettel IDC, VNPT, FPT, BizFly, Vietnix, AZDIGI, iNET...) | Usually a web console or VNC in the customer portal: use method B. |

A key added in the panel often applies only to **new** servers. For an existing server, use method B.

## Method B: paste one line in the web console (any provider)

1. The user opens the provider's web console or VNC for the VPS ("Console", "Launch console", "Access" or "VNC") and logs in with the root password from the welcome email.
2. They paste the `ONE_LINER` printed by `connect` and press Enter:
   ```
   mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo 'ssh-ed25519 AAAA... ezyplatform-vps-<name>' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
   ```
3. Run `connect` again.

Browser consoles sometimes mangle pasted text (missing characters, a different keyboard layout). If `connect` still fails, ask them to run `tail -1 ~/.ssh/authorized_keys` in the console and compare it with `PUBLIC_KEY`.

## Method C: their own Terminal with the password (if they can SSH with a password)

On macOS or Linux, the user opens **Terminal** (Windows: **PowerShell**) and runs the `SSH_COPY_ID` line, then types the VPS password **there** (it is not shown while typing):
```
ssh-copy-id -i ~/.ssh/ezyvps_<name>.pub -p 22 root@<IP>
```
Windows has no `ssh-copy-id`. Use this instead (one line, then type the password):
```
type $env:USERPROFILE\.ssh\ezyvps_<name>.pub | ssh -p 22 root@<IP> "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
```
Do not run these yourself: they need the password typed interactively.

## Troubleshooting `connect`

| Output | Meaning and fix |
|---|---|
| `ssh=denied` | Key not added yet, added to another user, or added with a broken paste. Check the user, then method B again. |
| `Connection timed out` / `No route to host` | Wrong IP, VPS off, or the provider firewall blocks port 22. Ask the user to check that the VPS is running in the dashboard and that the firewall allows SSH. |
| `Connection refused` | SSH runs on another port: ask (`--port 2222`). |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | The VPS was rebuilt and has a new identity. Confirm with the user that it was rebuilt, then remove the old entry with `ssh-keygen -R <IP>` (this only edits `~/.ssh/known_hosts` on this computer). |
| `NEED sudo` | The user is not root and has no password-less sudo. Easiest is to connect as root. Otherwise the user runs the printed `sudoers` line in the console once. |
| `NEED python3` | Run `sh -- "apt-get update && apt-get install -y python3"` after telling the user. |

## Revoking access later

Tell the user how: on the VPS, remove the line ending in `ezyplatform-vps-<name>` from `~/.ssh/authorized_keys`, or delete the key in the provider panel. On this computer, the key is `~/.ssh/ezyvps_<name>` and the saved server is in `~/.ezyplatform/vps.json`. Only delete those if the user asks.
