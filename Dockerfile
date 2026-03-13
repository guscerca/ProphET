# ============================================================
# ProphET Docker image
# Packages the Perl pipeline + FastAPI web interface.
# Build:  docker build -t prophet .
# Run:    docker run -p 8000:8000 -e S3_BUCKET=my-bucket prophet
# Standalone CLI still works inside the container:
#   docker run --rm -v $(pwd)/data:/data prophet \
#     perl /app/ProphET_standalone.pl --fasta_in /data/genome.fasta \
#       --gff_in /data/genome.gff --outdir /data/out
# ============================================================

FROM ubuntu:22.04

# Avoid interactive prompts during package installation
ENV DEBIAN_FRONTEND=noninteractive \
    TZ=UTC \
    PROPHET_DIR=/app \
    WORK_DIR=/tmp/prophet_jobs \
    PATH="/app/blast-2.2.26/bin:${PATH}"

# ------------------------------------------------------------------
# 1. System packages
# ------------------------------------------------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
        # ProphET runtime deps
        emboss \
        bedtools \
        libgd-perl \
        libgd-svg-perl \
        # Perl toolchain
        perl \
        cpanminus \
        make \
        gcc \
        # Python runtime
        python3 \
        python3-pip \
        # Utilities
        wget \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# ------------------------------------------------------------------
# 2. Legacy BLAST 2.2.26  (blastall / formatdb — required by ProphET)
# ------------------------------------------------------------------
RUN wget -q \
    "ftp://ftp.ncbi.nlm.nih.gov/blast/executables/legacy.NOTSUPPORTED/2.2.26/blast-2.2.26-x64-linux.tar.gz" \
    -O /tmp/blast.tar.gz \
    && tar -xzf /tmp/blast.tar.gz -C /app_tmp 2>/dev/null || \
       ( mkdir -p /app_tmp && tar -xzf /tmp/blast.tar.gz -C /app_tmp ) \
    && rm /tmp/blast.tar.gz

# We'll put BLAST in /app after the COPY, so use a temp location
RUN mkdir -p /blast_tmp && \
    wget -q \
    "ftp://ftp.ncbi.nlm.nih.gov/blast/executables/legacy.NOTSUPPORTED/2.2.26/blast-2.2.26-x64-linux.tar.gz" \
    -O /tmp/blast.tar.gz && \
    tar -xzf /tmp/blast.tar.gz -C /blast_tmp && \
    cp -r /blast_tmp/blast-2.2.26 /usr/local/blast-2.2.26 && \
    ln -sf /usr/local/blast-2.2.26/bin/blastall   /usr/local/bin/blastall && \
    ln -sf /usr/local/blast-2.2.26/bin/formatdb    /usr/local/bin/formatdb && \
    rm -rf /blast_tmp /tmp/blast.tar.gz /app_tmp 2>/dev/null; true

# ------------------------------------------------------------------
# 3. Perl CPAN modules
# ------------------------------------------------------------------
RUN cpanm --notest --quiet \
        Bio::Perl \
        SVG \
        GD \
        GD::SVG \
        Bio::Graphics \
        LWP::Simple \
        XML::Simple \
        Mozilla::CA \
        LWP::Protocol::https

# ------------------------------------------------------------------
# 4. Copy ProphET source
# ------------------------------------------------------------------
WORKDIR /app
COPY . /app/

# ------------------------------------------------------------------
# 5. Python web dependencies
# ------------------------------------------------------------------
RUN pip3 install --no-cache-dir -r /app/web/requirements.txt

# ------------------------------------------------------------------
# 6. Run ProphET installer
#    Downloads phage protein DB from NCBI and clones GFFLib.
#    This layer will be cached after the first build.
# ------------------------------------------------------------------
RUN perl /app/INSTALL.pl

# ------------------------------------------------------------------
# 7. Entrypoint / default command
# ------------------------------------------------------------------
EXPOSE 8000

# Default: start the web server.
# Override CMD to run the CLI directly (see top-of-file comment).
CMD ["uvicorn", "web.app:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "2"]
