from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

SCORED_FIELDS = [
    "supplier_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "total",
    "tax_amount",
    "line_items",
    "status",
]


def _dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _norm_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value).strip()


def _line_items_match(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> bool:
    if len(expected) != len(actual):
        return False
    for exp, act in zip(expected, actual, strict=True):
        if _norm_str(exp.get("description")) != _norm_str(act.get("description")):
            return False
        if _dec(exp.get("quantity")) != _dec(act.get("quantity")):
            return False
        if _dec(exp.get("unit_price")) != _dec(act.get("unit_price")):
            return False
        if _dec(exp.get("amount")) != _dec(act.get("amount")):
            return False
    return True


def compare_field(field: str, expected: Any, actual: Any) -> bool:
    if field in {"total", "tax_amount"}:
        return _dec(expected) == _dec(actual)
    if field == "line_items":
        return _line_items_match(expected or [], actual or [])
    return _norm_str(expected) == _norm_str(actual)


def run_eval(base_url: str, samples_dir: Path, timeout: float) -> tuple[float, int]:
    expected_path = samples_dir / "expected.json"
    invoices_dir = samples_dir / "invoices"

    expected_items: list[dict[str, Any]] = json.loads(expected_path.read_text(encoding="utf-8"))
    field_hits: dict[str, int] = {field: 0 for field in SCORED_FIELDS}
    costs: list[float] = []
    latencies: list[int] = []
    provider = "unknown"
    model = "unknown"

    print(f"Running evaluation against {base_url} ({len(expected_items)} invoices)...\n")

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout) as client:
        health = client.get("/health")
        health.raise_for_status()

        for expected in expected_items:
            filename = expected["file"]
            invoice_text = (invoices_dir / filename).read_text(encoding="utf-8")

            resp = client.post(
                "/invoices",
                json={"text": invoice_text, "source_filename": filename},
            )
            resp.raise_for_status()
            actual = resp.json()

            meta = actual.get("meta") or {}
            provider = meta.get("provider", provider)
            model = meta.get("model", model)
            cost_usd = float(meta.get("cost_usd", 0.0))
            latency_ms = int(meta.get("latency_ms", 0))
            tokens_in = int(meta.get("input_tokens", 0))
            tokens_out = int(meta.get("output_tokens", 0))
            tokens_thought = int(meta.get("thought_tokens", 0))

            costs.append(cost_usd)
            latencies.append(latency_ms)

            mismatches: list[str] = []
            for field in SCORED_FIELDS:
                if compare_field(field, expected.get(field), actual.get(field)):
                    field_hits[field] += 1
                else:
                    mismatches.append(
                        f"{field}: expected={expected.get(field)!r} actual={actual.get(field)!r}"
                    )

            marker = "PASS" if not mismatches else "DIFF"
            tok_summary = f"in={tokens_in} out={tokens_out}"
            if tokens_thought:
                tok_summary += f" thought={tokens_thought}"
            print(
                f"[{marker}] {filename:<15} status={actual['status']:<8} "
                f"cost=${cost_usd:.6f}  latency={latency_ms:>5}ms  ({tok_summary})"
            )

            if expected["status"] == "rejected" or actual["status"] == "rejected":
                print(f"       expected reason: {expected.get('rejection_reason')}")
                print(f"       actual reason:   {actual.get('rejection_reason')}")
            for diff in mismatches:
                print(f"       MISMATCH -> {diff}")

    total_docs = len(expected_items)
    print("\n" + "=" * 68)
    print(f"Provider / Model : {provider} / {model}")
    print("=" * 68)
    print(f"{'Field':<20} {'Correct':>10} {'Accuracy':>12}")
    print("-" * 44)
    total_hits = 0
    for field in SCORED_FIELDS:
        hits = field_hits[field]
        total_hits += hits
        pct = (hits / total_docs) * 100
        print(f"{field:<20} {f'{hits}/{total_docs}':>10} {pct:>11.1f}%")

    overall_accuracy = total_hits / (total_docs * len(SCORED_FIELDS))
    print("-" * 44)
    print(
        f"{'OVERALL':<20} {f'{total_hits}/{total_docs * len(SCORED_FIELDS)}':>10} "
        f"{overall_accuracy * 100:>11.1f}%"
    )

    total_cost = sum(costs)
    avg_cost = total_cost / total_docs
    min_cost = min(costs)
    max_cost = max(costs)
    avg_latency = sum(latencies) / total_docs

    print("\nCost & Latency Summary:")
    print(f"  Total cost ({total_docs} docs) : ${total_cost:.6f}")
    print(f"  Avg cost / document  : ${avg_cost:.6f}")
    print(f"  Min / Max / document : ${min_cost:.6f} / ${max_cost:.6f}")
    print(f"  Avg latency / doc    : {avg_latency:.0f} ms")
    if provider == "local" and total_cost == 0.0:
        print("  Note: $0.00 external API cost (set LOCAL_GPU_HOURLY_COST_USD to estimate GPU TCO).")
    print("=" * 68)

    return overall_accuracy, total_docs


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate the running invoice intake service against sample invoices."
    )
    parser.add_argument(
        "--base-url",
        default="http://localhost:8000",
        help="Base URL of the running invoice intake API.",
    )
    parser.add_argument(
        "--samples-dir",
        type=Path,
        default=Path("samples_v0.1"),
        help="Path to the directory containing expected.json and invoices/.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Per-request HTTP timeout in seconds.",
    )
    parser.add_argument(
        "--fail-under",
        type=float,
        default=None,
        help="Optional minimum overall field accuracy in [0.0, 1.0] to exit 0.",
    )
    args = parser.parse_args()

    accuracy, _ = run_eval(
        base_url=args.base_url,
        samples_dir=args.samples_dir,
        timeout=args.timeout,
    )
    if args.fail_under is not None and accuracy < args.fail_under:
        print(f"Overall accuracy {accuracy:.3f} is below threshold {args.fail_under:.3f}.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
