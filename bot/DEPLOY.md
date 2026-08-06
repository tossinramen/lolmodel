# Deploying the Kalshi bot on the DigitalOcean droplet

Target: Ubuntu 24.04, 512 MB RAM, ~3.8 GB free disk. No Docker — a plain venv
plus a systemd service. The bot needs ~37 MB RAM and ~70 MB disk.

The model is **not** installed here: `serve.py` needs ~253 MB of RAM, which does
not fit. The bot calls the deployed model over HTTP via `MODEL_API_BASE`.

Run everything below **on the droplet** (`ssh conductor@64.227.9.126`), not on
your own machine.

---

## 0. One-time: swap (do this first)

With 512 MB RAM and no swap, a memory spike gets a process killed — possibly the
bet-tracker rather than the bot. 1 GB of swap is enough of a cushion.

```bash
sudo fallocate -l 1G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h            # Swap should now show 1.0Gi
```

## 1. System packages

```bash
sudo apt update
sudo apt install -y python3-venv git
```

## 2. Code

A shallow clone keeps this at ~39 MB; a full clone drags in ~275 MB of history
plus ~400 MB of match CSVs that the bot never reads.

```bash
sudo mkdir -p /opt/lolbot
sudo chown $USER:$USER /opt/lolbot
git clone --depth 1 https://github.com/tossinramen/lolmodel.git /opt/lolbot
cd /opt/lolbot
```

## 3. Python environment

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r bot/requirements.txt
```

## 4. Secrets

These are gitignored, so they are never in the clone — create them here.
**Never commit them, never paste them into chat or a ticket.**

```bash
cp .env.example .env
nano .env
```

Set at minimum:

```
KALSHI_API_KEY_ID=<the key id>
KALSHI_PRIVATE_KEY_PATH=/opt/lolbot/bot/kalshi_key.pem
KALSHI_API_BASE=https://external-api.demo.kalshi.co/trade-api/v2
MODEL_API_BASE=https://lolmodel.vercel.app/api
```

Keep `KALSHI_API_BASE` on the **demo** host until the bot has run clean for a
while. Production is `https://api.elections.kalshi.com/trade-api/v2`.

Then the private key — paste the whole PEM including the
`-----BEGIN/END-----` lines:

```bash
nano bot/kalshi_key.pem
chmod 600 .env bot/kalshi_key.pem
```

## 5. Verify before running anything continuously

```bash
cd /opt/lolbot
.venv/bin/python bot/smoke_test.py      # auth works, balance reads
.venv/bin/python bot/tonight.py 24      # tonight's markets + volume
.venv/bin/python bot/dry_run.py         # one pass, places NOTHING
```

`smoke_test.py` printing `AUTH WORKS` is the gate. A 401 means the key id, the
PEM, or `KALSHI_API_BASE` disagree (a demo key will not authenticate against
production, and vice versa).

## 6. Run it 24/7 (systemd)

```bash
sudo nano /etc/systemd/system/lolbot.service
```

```ini
[Unit]
Description=Kalshi LoL dry-run bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=conductor
WorkingDirectory=/opt/lolbot
ExecStart=/opt/lolbot/.venv/bin/python /opt/lolbot/bot/dry_run.py --loop
Restart=always
RestartSec=30
# keep one misbehaving process from taking the box (and the bet-tracker) down
MemoryMax=200M

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now lolbot
systemctl status lolbot
```

`enable` makes it start on reboot; `Restart=always` brings it back if it
crashes.

## 7. Day-to-day

```bash
journalctl -u lolbot -f          # live logs
journalctl -u lolbot -n 100      # last 100 lines
sudo systemctl restart lolbot    # after a config change
sudo systemctl stop lolbot       # kill switch
```

Deploy new code:

```bash
cd /opt/lolbot && git pull && sudo systemctl restart lolbot
```

## 8. Going live (only after the dry run looks right for several match days)

1. Read the ledger and sanity-check the proposed bets by hand.
2. Switch `KALSHI_API_BASE` to the production host in `.env`.
3. Start with a small `BOT_BANKROLL` and low `BOT_MAX_UNITS`.
4. Restart, then watch the first session closely.

`sudo systemctl stop lolbot` is the kill switch — use it without hesitation.

## Notes

- `journald` is capped at 200 MB (`SystemMaxUse` in
  `/etc/systemd/journald.conf`); it was previously eating 875 MB.
- `MemoryMax=200M` in the unit is a hard ceiling for the bot. It normally uses
  ~37 MB, so hitting that limit means something is wrong.
- Do not install the training/serving requirements here — `lightgbm`, `sklearn`
  and the artifacts will not fit in 512 MB alongside the bet-tracker.
