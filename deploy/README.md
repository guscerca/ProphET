# Deploying ProphET to AWS (EC2 + Docker)

## Overview

```
Browser → EC2 (port 8000) → FastAPI (Python)
                               └─► ProphET_standalone.pl (Perl)
                               └─► S3  (inputs + results)
```

The Perl pipeline and standalone CLI remain **unchanged**.
The FastAPI layer simply invokes `ProphET_standalone.pl` as a subprocess.

---

## Prerequisites

| What | Detail |
|------|--------|
| AWS account | With EC2 and S3 access |
| S3 bucket | Create one: `aws s3 mb s3://my-prophet-jobs` |
| EC2 instance role | Needs `s3:GetObject`, `s3:PutObject`, `s3:ListBucket` on your bucket |
| EC2 instance type | **t3.medium** or larger (BLAST is CPU-intensive; t3.xlarge recommended for production) |
| AMI | Ubuntu 22.04 LTS (e.g. `ami-0c7217cdde317cfec` in us-east-1) |

---

## Step-by-step

### 1. Create the S3 bucket

```bash
aws s3 mb s3://my-prophet-jobs --region us-east-1
```

### 2. Create an IAM role for EC2

Create a role with this inline policy (replace `my-prophet-jobs`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject","s3:PutObject","s3:DeleteObject"],
      "Resource": "arn:aws:s3:::my-prophet-jobs/*"
    },
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::my-prophet-jobs"
    }
  ]
}
```

Attach the role to your EC2 instance at launch.

### 3. Launch EC2 instance

```bash
aws ec2 run-instances \
  --image-id ami-0c7217cdde317cfec \
  --instance-type t3.xlarge \
  --key-name my-key \
  --security-group-ids sg-xxxxxxxx \
  --iam-instance-profile Name=prophet-ec2-role \
  --user-data file://deploy/ec2-setup.sh \
  --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":30}}]' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=prophet-web}]'
```

> The `ec2-setup.sh` user-data script will:
> 1. Install Docker
> 2. Clone this repository
> 3. Build the Docker image (~15–20 min — installs Perl deps + downloads phage DB)
> 4. Register a systemd service that starts on boot

### 4. Configure the security group

Allow inbound on port **8000** (or 80/443 if using a load balancer):

```bash
aws ec2 authorize-security-group-ingress \
  --group-id sg-xxxxxxxx \
  --protocol tcp --port 8000 --cidr 0.0.0.0/0
```

### 5. Access the interface

```
http://<EC2-public-IP>:8000
```

---

## Manual setup (if not using user-data)

```bash
# SSH into the instance
ssh -i my-key.pem ubuntu@<ip>

# Set required variables
export S3_BUCKET=my-prophet-jobs
export AWS_REGION=us-east-1

# Run the setup script
sudo -E bash /path/to/deploy/ec2-setup.sh
```

---

## Running with docker compose locally

```bash
# No S3 (local disk only — results lost on container restart)
docker compose up

# With S3
S3_BUCKET=my-prophet-jobs docker compose up
```

---

## Standalone CLI (unchanged)

The Docker image can also run the original Perl pipeline directly:

```bash
docker run --rm \
  -v $(pwd)/data:/data \
  prophet:latest \
  perl /app/ProphET_standalone.pl \
    --fasta_in /data/genome.fasta \
    --gff_in   /data/genome.gff \
    --outdir   /data/out
```

Or without Docker (original installation):

```bash
./ProphET_standalone.pl --fasta_in genome.fasta --gff_in genome.gff --outdir out
```

---

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `S3_BUCKET` | _(empty)_ | S3 bucket name. If blank, results are stored on local disk only. |
| `AWS_REGION` | `us-east-1` | AWS region for S3 |
| `PROPHET_DIR` | `/app` | ProphET installation root (inside container) |
| `WORK_DIR` | `/tmp/prophet_jobs` | Scratch directory for job files |
| `AWS_ACCESS_KEY_ID` | — | Only needed if not using an EC2 instance role |
| `AWS_SECRET_ACCESS_KEY` | — | Only needed if not using an EC2 instance role |

---

## Cost estimate (rough)

| Resource | Size | $/month |
|----------|------|---------|
| EC2 t3.xlarge (on-demand) | 24/7 | ~$120 |
| EC2 t3.medium (on-demand) | 24/7 | ~$30 |
| S3 storage (10 GB) | — | ~$0.23 |
| S3 requests | — | ~$1 |

**Tip:** Use a t3.medium for low traffic and stop the instance when idle to reduce costs.

---

## Production hardening (optional)

- Put an **Application Load Balancer** in front for HTTPS (ACM certificate).
- Use **EBS** volume (mounted at `/tmp/prophet_jobs`) so scratch files persist across container restarts.
- Enable **CloudWatch** log groups and point Docker logs there: add `--log-driver=awslogs` to the compose file.
- Restrict the security group to known IP ranges instead of `0.0.0.0/0`.
