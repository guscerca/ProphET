#!/usr/bin/env bash
# =============================================================================
# ec2-setup.sh — Bootstrap script for an EC2 instance running ProphET Web
#
# Usage (as EC2 user-data or run manually as root/ec2-user):
#   bash ec2-setup.sh
#
# Required environment variables (set before running, or edit below):
#   REPO_URL     - Git clone URL for ProphET (or leave blank to use current dir)
#   S3_BUCKET    - S3 bucket for job inputs/outputs
#   AWS_REGION   - AWS region (default: us-east-1)
#   DOMAIN       - Optional. Public domain/IP for the instance (for HTTPS later)
# =============================================================================
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/gustavo11/ProphET.git}"
INSTALL_DIR="${INSTALL_DIR:-/opt/prophet}"
S3_BUCKET="${S3_BUCKET:-}"
AWS_REGION="${AWS_REGION:-us-east-1}"
DOCKER_COMPOSE_VERSION="2.27.0"

log() { echo "[$(date '+%H:%M:%S')] $*"; }

# ---------------------------------------------------------------------------
# 1. System updates + Docker
# ---------------------------------------------------------------------------
log "Installing system packages..."
apt-get update -y
apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    gnupg \
    lsb-release \
    git \
    awscli

# Docker CE
if ! command -v docker &>/dev/null; then
    log "Installing Docker..."
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
        | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    echo \
        "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
         https://download.docker.com/linux/ubuntu \
         $(lsb_release -cs) stable" \
        > /etc/apt/sources.list.d/docker.list
    apt-get update -y
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin
    systemctl enable --now docker
fi

# Docker Compose plugin
if ! docker compose version &>/dev/null; then
    log "Installing Docker Compose plugin..."
    mkdir -p /usr/local/lib/docker/cli-plugins
    curl -SL \
        "https://github.com/docker/compose/releases/download/v${DOCKER_COMPOSE_VERSION}/docker-compose-linux-x86_64" \
        -o /usr/local/lib/docker/cli-plugins/docker-compose
    chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
fi

# Add ubuntu/ec2-user to docker group
for USR in ubuntu ec2-user; do
    id "$USR" &>/dev/null && usermod -aG docker "$USR" || true
done

# ---------------------------------------------------------------------------
# 2. Clone / update ProphET
# ---------------------------------------------------------------------------
if [ ! -d "$INSTALL_DIR" ]; then
    log "Cloning ProphET to $INSTALL_DIR..."
    git clone "$REPO_URL" "$INSTALL_DIR"
else
    log "Updating ProphET in $INSTALL_DIR..."
    git -C "$INSTALL_DIR" pull
fi

# ---------------------------------------------------------------------------
# 3. Write environment file
# ---------------------------------------------------------------------------
log "Writing .env file..."
cat > "$INSTALL_DIR/.env" <<EOF
S3_BUCKET=${S3_BUCKET}
AWS_REGION=${AWS_REGION}
# AWS credentials are picked up from the EC2 instance role automatically.
# Uncomment and fill in only if you are NOT using an instance role:
# AWS_ACCESS_KEY_ID=
# AWS_SECRET_ACCESS_KEY=
EOF
chmod 600 "$INSTALL_DIR/.env"

# ---------------------------------------------------------------------------
# 4. Build Docker image
#    (This takes 10-20 minutes on first run because INSTALL.pl downloads the
#     phage protein DB and installs Perl CPAN modules.)
# ---------------------------------------------------------------------------
log "Building Docker image (this may take 15-20 minutes)..."
cd "$INSTALL_DIR"
docker build -t prophet:latest .

# ---------------------------------------------------------------------------
# 5. Create systemd service so the container restarts on reboot
# ---------------------------------------------------------------------------
log "Creating systemd service..."
cat > /etc/systemd/system/prophet.service <<'UNIT'
[Unit]
Description=ProphET Web Interface
After=docker.service
Requires=docker.service

[Service]
WorkingDirectory=/opt/prophet
EnvironmentFile=/opt/prophet/.env
ExecStartPre=-/usr/bin/docker compose down
ExecStart=/usr/bin/docker compose up --remove-orphans
ExecStop=/usr/bin/docker compose down
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable prophet
systemctl start prophet

log ""
log "==================================================================="
log " ProphET Web is running."
log " Open http://$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4):8000"
log "==================================================================="
