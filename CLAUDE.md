# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What is ProphET

ProphET (Prophage Estimation Tool) is a Perl-based standalone tool for identifying prophage sequences in bacterial genomes. It uses BLAST to match bacterial protein sequences against a curated phage protein database, then applies a sliding window algorithm to detect genomic regions enriched for phage-like genes.

## Installation

Before running ProphET, install dependencies (Linux only) and run the installer from the repo root:

```bash
# System dependencies (Ubuntu/Debian)
sudo apt-get install emboss bedtools libgd-perl libgd-svg-perl

# BLAST legacy (required — not standard BLAST+)
wget ftp://ftp.ncbi.nlm.nih.gov/blast/executables/legacy.NOTSUPPORTED/2.2.26/blast-2.2.26-x64-linux.tar.gz
tar -xvzf blast-2.2.26-x64-linux.tar.gz
PATH=$PATH:$(pwd)/blast-2.2.26/bin

# Perl modules
cpanm Bio::Perl SVG GD GD::SVG Bio::Graphics LWP::Simple XML::Simple Mozilla::CA LWP::Protocol::https

# Run installer (downloads phage DB from NCBI and clones GFFLib)
./INSTALL.pl
```

The installer writes detected binary paths to `config.dir/Third_party_programs_paths.log` and clones `https://github.com/gustavo11/GFFLib.git` into `UTILS.dir/GFFLib/`.

## Running ProphET

```bash
# Basic run
./ProphET_standalone.pl --fasta_in <genome.fasta> --gff_in <genome.gff> --outdir <output_dir>

# With separate tRNA GFF
./ProphET_standalone.pl --fasta_in genome.fasta --gff_in genome.gff --gff_trna trna.gff --outdir out

# Tune sensitivity
./ProphET_standalone.pl --fasta_in genome.fasta --gff_in genome.gff --outdir out \
  --evalue_cutoff 0.00001 --window_size 10000
```

## Testing

```bash
# Run the test case (takes ~5 minutes)
./ProphET_standalone.pl --fasta test.fasta --gff_in test.gff --outdir test

# Validate output coordinates (CI check — allows up to 15000 bp deviation)
paste test/phages_coords expected_output_of_test/phages_coords | \
  awk 'BEGIN{count=0} $3-$7>15000||$7-$3>15000{count++} $4-$8>15000||$8-$4>15000{count++} {print $0} END{if(count!=0){print count; exit 1}}'
```

Expected output: two prophage regions in `test/phages_coords`, FASTA sequences in `test/NC_005362.1.phage_*.fas`, and an SVG diagram.

## Update phage database

```bash
./INSTALL.pl --update_db_only
```

## Architecture

The pipeline in `ProphET_standalone.pl` processes each scaffold/chromosome independently:

1. **Input parsing** — Uses `UTILS.dir/GFFLib/GFFFile.pm` to parse GFF3; splits multi-scaffold inputs into per-scaffold FASTA and GFF files.
2. **Protein extraction** — `UTILS.dir/gff2gene_protein_seq.pl` translates CDS features to protein sequences.
3. **BLAST search** — Runs `blastall` (legacy BLAST) against `PhrophET_phage_proteins_database.dir/Phage_proteins_without_ABC-t.db`. Supports local or UGER grid execution.
4. **Density sliding window** (`compute_density_sliding_windows`) — 10,000 bp window with 1,000 bp steps; uses `bedtools intersect` to count phage-matching nucleotides per window.
5. **Cluster grouping** (`group_consecutive_windows`) — Groups consecutive windows where phage content exceeds half the window size; merges overlapping clusters via `UTILS.dir/union.pl`.
6. **Trimming** (`trim_phages`) — Discards clusters with fewer than 8 phage-matching genes.
7. **Border refinement** (`trim_phages_by_trna_or_coding_gene`) — Trims to outermost phage-matching gene; extends up to 3 kb to include nearby tRNA genes (canonical prophage integration sites).
8. **Output** — Writes coordinates to `outdir/phages_coords`; extracts FASTA sequences with EMBOSS `extractseq`; renders an SVG diagram via `UTILS.dir/gff2graph-from-scratch.pl` (uses `Bio::Graphics`).

### Key paths

| Path | Purpose |
|------|---------|
| `ProphET_standalone.pl` | Main pipeline script |
| `INSTALL.pl` | Installer — finds binaries, downloads DB, builds BLAST index |
| `UTILS.dir/GFFLib/` | GFF3 parsing library (cloned at install time) |
| `UTILS.dir/gff2gene_protein_seq.pl` | CDS → protein translation |
| `UTILS.dir/union.pl` | Merges overlapping coordinate intervals |
| `UTILS.dir/gff2graph-from-scratch.pl` | SVG genome diagram renderer |
| `config.dir/Third_party_programs_paths.log` | Binary paths written by installer |
| `config.dir/Prophages_names_sem_Claviviridae_Guttaviridae-TxID` | Phage family taxonomy IDs for DB download |
| `PhrophET_phage_proteins_database.dir/` | BLAST database (created at install time) |

### GFF input requirements

- Must follow [GFF3 spec](https://github.com/The-Sequence-Ontology/Specifications/blob/master/gff3.md)
- Sequence IDs in FASTA headers must exactly match the first column (source field) of the GFF
- tRNAs can be in the main GFF or a separate file (`--gff_trna`)
- Use `GFFLib/gff_rewrite --input <in> --output <out> --add_missing_features` to convert non-compliant GFFs

### Important notes

- **Legacy BLAST only** — requires `blastall`/`formatdb` (v2.2.26 recommended), not BLAST+
- **Linux only** — relies on shell utilities (`awk`, `grep`, `sed`) via backtick calls throughout
- The `--grid` option is Broad Institute UGER-specific and will not work outside that environment
- Database coordinates in `phages_coords` may differ slightly between runs because the DB is updated on each install
