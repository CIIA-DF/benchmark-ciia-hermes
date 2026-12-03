"""Coleta os runs de um lote e gera os arquivos que ``evaluation.metrics`` lê.

Entrada: manifesto JSON Lines de ``scripts.benchmark_batch``. Para cada run concluído grava
``<run_id>.json`` (ExperimentRun já avaliado pela rubrica determinística). Runs sem registro
(falha, prazo ou não enviado) vão para ``sem_registro.jsonl`` e NÃO entram nas métricas:
relate-os à parte, ou a taxa de sucesso ficará superestimada.
"""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

import httpx

from contracts.models import ExperimentRun
from evaluation.rubric_auto import evaluate_run


def collect(http: httpx.Client, manifest: list[dict], out: Path) -> Counter:
    out.mkdir(parents=True, exist_ok=True)
    totals: Counter = Counter()
    missing = []
    for row in manifest:
        stored = None
        if row.get("run_id"):
            response = http.get(f"/runs/{row['run_id']}")
            response.raise_for_status()
            stored = response.json()
        result = (stored or {}).get("result") or {}
        if not result.get("experiment"):
            status = stored["status"] if stored else row["status"]
            missing.append({**row, "status": status, "error_code": result.get("error_code")})
            totals[row["executor"], "sem_registro"] += 1
            continue
        run = ExperimentRun.model_validate(result["experiment"])
        run = evaluate_run(run, response=result.get("answer", ""))
        (out / f"{run.run_id}.json").write_text(
            run.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        totals[row["executor"], "registrado"] += 1
    # Extensão .jsonl: evaluation.metrics lê todo *.json da pasta como ExperimentRun.
    (out / "sem_registro.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in missing), encoding="utf-8"
    )
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, default=Path("evaluation/results"))
    args = parser.parse_args()
    token = os.environ.get("BACKEND_OPERATOR_TOKEN")
    if not token:
        parser.error("Defina BACKEND_OPERATOR_TOKEN no ambiente privado.")
    # utf-8-sig: o redirecionamento do PowerShell grava BOM.
    encoding = "utf-16" if args.manifest.read_bytes()[:2] == b"\xff\xfe" else "utf-8-sig"
    lines = args.manifest.read_text(encoding=encoding).splitlines()
    manifest = [json.loads(line) for line in lines if line.strip()]
    with httpx.Client(
        base_url=os.getenv("BACKEND_URL", "http://127.0.0.1:8000"),
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
    ) as http:
        totals = collect(http, manifest, args.output)
    for (executor, kind), count in sorted(totals.items()):
        print(f"{executor} {kind}={count}")


if __name__ == "__main__":
    main()
