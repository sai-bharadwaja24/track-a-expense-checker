param(
    [switch]$WithDocker
)

$ErrorActionPreference = "Stop"

if ($WithDocker) {
    docker compose up -d
    Start-Sleep -Seconds 4
}

python scripts/generate_data.py
python scripts/split_data.py
python scripts/load_db.py
python scripts/benchmark_queries.py
python scripts/evaluate.py
pytest -v
