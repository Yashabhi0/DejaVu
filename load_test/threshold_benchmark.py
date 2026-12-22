"""
Standalone Offline Semantic Similarity Threshold Benchmark (Stage 7 Experiment).

Evaluates semantic cache hit/miss behavior across candidate similarity thresholds
(0.94, 0.93, 0.92, 0.91, 0.90) without calling external provider APIs (Groq).

Outputs:
- Terminal formatted report
- load_test/results/threshold_benchmark.json
- load_test/results/threshold_benchmark.md
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np

from app.core.embeddings import embed_text
from app.core.normalization import normalize_text


CANONICAL_PROMPT = "What is the capital of France?"

EQUIVALENT_PROMPTS = [
    "Which city is the capital of France?",
    "Can you tell me the capital city of France?",
    "What city serves as France's capital?",
]

UNRELATED_PROMPTS = [
    "What is the capital of Germany?",
    "What is Python?",
    "How does photosynthesis work?",
]

THRESHOLDS = [0.94, 0.93, 0.92, 0.91, 0.90]


def calculate_cosine_similarity(vec1: list[float], vec2: list[float]) -> float:
    """Calculate cosine similarity between two normalized 1D vectors."""
    v1 = np.array(vec1, dtype=np.float32)
    v2 = np.array(vec2, dtype=np.float32)
    return float(np.dot(v1, v2))


def run_benchmark() -> dict[str, Any]:
    # 1. Embed canonical prompt
    canonical_norm = normalize_text(CANONICAL_PROMPT)
    canonical_emb = embed_text(canonical_norm)

    # 2. Embed equivalent prompts
    eq_evals = []
    for prompt in EQUIVALENT_PROMPTS:
        norm_p = normalize_text(prompt)
        emb = embed_text(norm_p)
        score = calculate_cosine_similarity(canonical_emb, emb)
        eq_evals.append({"prompt": prompt, "score": score, "category": "equivalent"})

    # 3. Embed unrelated prompts
    unrelated_evals = []
    for prompt in UNRELATED_PROMPTS:
        norm_p = normalize_text(prompt)
        emb = embed_text(norm_p)
        score = calculate_cosine_similarity(canonical_emb, emb)
        unrelated_evals.append({"prompt": prompt, "score": score, "category": "unrelated"})

    all_test_prompts = eq_evals + unrelated_evals

    results_by_threshold: list[dict[str, Any]] = []

    for t in THRESHOLDS:
        prompt_results = []
        
        # Canonical seed evaluation
        prompt_results.append({
            "prompt": CANONICAL_PROMPT,
            "category": "canonical",
            "similarity_score": 1.0,
            "result": "SEED",
            "is_hit": True,
        })

        semantic_hits = 0
        semantic_misses = 0
        false_hits = 0

        for item in all_test_prompts:
            prompt = item["prompt"]
            cat = item["category"]
            score = item["score"]
            is_hit = score >= t

            if cat == "equivalent":
                if is_hit:
                    semantic_hits += 1
                    res_str = "HIT"
                else:
                    semantic_misses += 1
                    res_str = "MISS"
            else:  # unrelated
                if is_hit:
                    false_hits += 1
                    res_str = "FALSE_HIT"
                else:
                    res_str = "MISS"

            prompt_results.append({
                "prompt": prompt,
                "category": cat,
                "similarity_score": round(score, 6),
                "result": res_str,
                "is_hit": is_hit,
            })

        is_safe = false_hits == 0
        safety_status = "SAFE (High Precision)" if is_safe else "UNSAFE (False Positive Risk)"

        results_by_threshold.append({
            "threshold": t,
            "canonical_seed_similarity": 1.0,
            "semantic_hits": semantic_hits,
            "semantic_misses": semantic_misses,
            "false_semantic_hits": false_hits,
            "safety_indicator": safety_status,
            "prompt_evaluations": prompt_results,
        })

    benchmark_data: dict[str, Any] = {
        "metadata": {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "canonical_prompt": CANONICAL_PROMPT,
            "embedding_model": "all-MiniLM-L6-v2",
            "thresholds_tested": THRESHOLDS,
        },
        "threshold_evaluations": results_by_threshold,
    }

    return benchmark_data


def format_terminal_output(data: dict[str, Any]) -> str:
    lines = []
    lines.append("==================================================================================")
    lines.append("       DEJAVU SEMANTIC CACHE — CONTROLLED THRESHOLD EXPERIMENT BENCHMARK          ")
    lines.append("==================================================================================")
    lines.append(f"Canonical Seed: '{data['metadata']['canonical_prompt']}'")
    lines.append(f"Embedding Model: {data['metadata']['embedding_model']}")
    lines.append(f"Timestamp: {data['metadata']['timestamp']}")
    lines.append("")

    for eval_item in data["threshold_evaluations"]:
        t = eval_item["threshold"]
        lines.append(f"THRESHOLD: {t:.2f}")
        lines.append("-" * 82)
        lines.append(f"{'Prompt':<48} | {'Similarity':<10} | {'Category':<11} | {'Result':<8}")
        lines.append("-" * 82)

        for p_res in eval_item["prompt_evaluations"]:
            p_text = p_res["prompt"]
            if len(p_text) > 45:
                p_text = p_text[:42] + "..."
            score_str = f"{p_res['similarity_score']:.4f}"
            lines.append(f"{p_text:<48} | {score_str:<10} | {p_res['category']:<11} | {p_res['result']:<8}")

        lines.append("-" * 82)
        lines.append(f"Semantic Hits:       {eval_item['semantic_hits']} / {len(EQUIVALENT_PROMPTS)}")
        lines.append(f"Semantic Misses:     {eval_item['semantic_misses']} / {len(EQUIVALENT_PROMPTS)}")
        lines.append(f"False Semantic Hits: {eval_item['false_semantic_hits']} / {len(UNRELATED_PROMPTS)}")
        lines.append(f"Safety Indicator:    {eval_item['safety_indicator']}")
        lines.append("")

    return "\n".join(lines)


def save_reports(data: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "threshold_benchmark.json"
    report_path = output_dir / "threshold_benchmark.md"

    # Save JSON
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    # Save Markdown report
    md_lines = []
    md_lines.append("# Controlled Semantic Similarity Threshold Benchmark Report")
    md_lines.append("")
    md_lines.append(f"**Executed:** {data['metadata']['timestamp']}  ")
    md_lines.append(f"**Embedding Model:** `{data['metadata']['embedding_model']}`  ")
    md_lines.append(f"**Canonical Seed Prompt:** `{data['metadata']['canonical_prompt']}`  ")
    md_lines.append("")
    md_lines.append("---")
    md_lines.append("")
    md_lines.append("## 1. Summary Comparison Table")
    md_lines.append("")
    md_lines.append("| Threshold | Semantic Hits (3 total) | Semantic Misses (3 total) | False Hits (Unrelated) | Precision / Safety |")
    md_lines.append("| :--- | :--- | :--- | :--- | :--- |")

    for item in data["threshold_evaluations"]:
        md_lines.append(
            f"| **{item['threshold']:.2f}** | {item['semantic_hits']} | {item['semantic_misses']} | {item['false_semantic_hits']} | {item['safety_indicator']} |"
        )

    md_lines.append("")
    md_lines.append("---")
    md_lines.append("")
    md_lines.append("## 2. Detailed Evaluation Per Threshold")
    md_lines.append("")

    for item in data["threshold_evaluations"]:
        t = item["threshold"]
        md_lines.append(f"### Threshold: `{t:.2f}`")
        md_lines.append("")
        md_lines.append("| Prompt | Category | Cosine Similarity | Classification Result |")
        md_lines.append("| :--- | :--- | :--- | :--- |")
        for p_eval in item["prompt_evaluations"]:
            md_lines.append(f"| `{p_eval['prompt']}` | `{p_eval['category']}` | `{p_eval['similarity_score']:.4f}` | **{p_eval['result']}** |")
        md_lines.append("")
        md_lines.append(f"- **Semantic Hit Rate:** `{item['semantic_hits'] / len(EQUIVALENT_PROMPTS) * 100:.1f}%`")
        md_lines.append(f"- **False Positive Count:** `{item['false_semantic_hits']}`")
        md_lines.append(f"- **Safety Status:** `{item['safety_indicator']}`")
        md_lines.append("")

    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))


def main() -> None:
    output_dir = Path("load_test/results")
    data = run_benchmark()
    term_output = format_terminal_output(data)
    print(term_output)
    save_reports(data, output_dir)
    print(f"[+] Saved JSON report to {output_dir / 'threshold_benchmark.json'}")
    print(f"[+] Saved Markdown report to {output_dir / 'threshold_benchmark.md'}")


if __name__ == "__main__":
    main()
