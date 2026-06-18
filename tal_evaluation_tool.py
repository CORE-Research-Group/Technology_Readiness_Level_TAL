#!/usr/bin/env python3
"""
TAL Evaluation Tool

A standalone command line tool for Technology Acceptance Level evaluations.

The implementation follows the TAL specification supplied by the user.
It includes

1. five TAL dimensions U, E, T, R, W
2. 7 point Likert scoring mapped to [0, 1] by (score - 1) / 6
3. cost adjusted usefulness x_U = u * a
4. non compensatory aggregation by exact minimum
5. optional soft minimum surrogate
6. TAL discretisation into levels 1 to 9
7. verifiability cap based on observed expert audit criteria
8. binding dimension diagnosis
9. Cronbach alpha for each dimension where sample size is sufficient
10. small sample item agreement diagnostics
11. Cohen kappa for two auditors
12. bootstrap confidence interval for the aggregate score and TAL level

Usage examples

Interactive questionnaire
    python tal_evaluation_tool.py interactive

Evaluate from a CSV file
    python tal_evaluation_tool.py csv responses.csv --auditor1-level 4 --auditor2-level 4

Create a template CSV
    python tal_evaluation_tool.py template tal_template.csv

CSV format

Each row is one practitioner respondent.
Columns should match the item identifiers produced by the template command.
Values must be Likert responses from 1 to 7.

For usefulness, the recommended default mode is direct.
The optional cost_adjusted mode requires utility items and affordability or low burden items.
The tool computes
    u = mean(mapped utility items)
    a = mean(mapped affordability items)
    U = u * a

The alternative direct mode treats usefulness items directly as x_U.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from statistics import NormalDist
except ImportError:
    NormalDist = None


DIMENSIONS = {
    "U": "Perceived usefulness",
    "E": "Ease of use under field conditions",
    "T": "Transparency",
    "R": "Reliability under changing conditions",
    "W": "Workflow alignment",
}


LIKERT_MIN = 1
LIKERT_MAX = 7
DEFAULT_BETA = 10.0
DEFAULT_BOOTSTRAP_REPLICATES = 10_000
DEFAULT_COMBINED_TEMPLATE_FILENAME = "tal_combined_positive_template.csv"
DEFAULT_COMBINED_EXAMPLE_FILENAME = "tal_default_template.csv"
CRONBACH_ALPHA_THRESHOLD = 0.70
COHEN_KAPPA_THRESHOLD = 0.60
ROUTINE_USE_THRESHOLD = 0.80


QUESTIONNAIRE = {
    "utility": [
        {
            "id": "utility_1",
            "dimension": "U",
            "construct": "operational_utility",
            "text": "Using this system improves the outcomes that matter on my farm, for example yield, input use, labour, or animal welfare.",
        },
    ],
    "affordability": [
        {
            "id": "affordability_1",
            "dimension": "U",
            "construct": "affordability",
            "text": "The cost, training, infrastructure adaptation, maintenance, and labour required by this system are manageable for me.",
        },
    ],
    "direct_usefulness": [
        {
            "id": "U_1",
            "dimension": "U",
            "construct": "direct_usefulness",
            "text": "Using this system improves the outcomes that matter on my farm, for example yield, input use, labour, or animal welfare.",
        },
        {
            "id": "U_2",
            "dimension": "U",
            "construct": "direct_usefulness",
            "text": "Using this system is worth the cost and effort it requires of me.",
        },
    ],
    "E": [
        {
            "id": "E_1",
            "dimension": "E",
            "construct": "ease_of_use",
            "text": "I can operate this system with the training and time I have, under real field conditions, such as dust, vibration, or poor connectivity.",
        },
        {
            "id": "E_2",
            "dimension": "E",
            "construct": "ease_of_use",
            "text": "Learning to operate this system was easy for me.",
        },
    ],
    "T": [
        {
            "id": "T_1",
            "dimension": "T",
            "construct": "transparency",
            "text": "I understand why the system produces the recommendations it does.",
        },
        {
            "id": "T_2",
            "dimension": "T",
            "construct": "transparency",
            "text": "When the system is likely to be wrong, I can tell.",
        },
    ],
    "R": [
        {
            "id": "R_1",
            "dimension": "R",
            "construct": "reliability",
            "text": "The system performs dependably across the range of conditions on my farm, such as soil, weather, breed, or season.",
        },
        {
            "id": "R_2",
            "dimension": "R",
            "construct": "reliability",
            "text": "I can predict when the system will and will not work well.",
        },
    ],
    "W": [
        {
            "id": "W_1",
            "dimension": "W",
            "construct": "workflow_alignment",
            "text": "The system's outputs arrive at the right time and in a form I can act on within my existing routine.",
        },
        {
            "id": "W_2",
            "dimension": "W",
            "construct": "workflow_alignment",
            "text": "Using the system does not force me to reorganise work in ways that cost me more than it saves.",
        },
    ],
}


TAL_LEVELS = {
    1: {
        "phase": "Awareness",
        "criterion": "Target practitioners are aware of the system, understand the problem it addresses, and articulate a non trivial use case in their own words.",
        "evidence": "Structured interview. Practitioner can state the use case unprompted.",
    },
    2: {
        "phase": "Initial exposure",
        "criterion": "Practitioners have interacted with the system in a controlled demonstration. Perceived usefulness is non zero on a validated instrument.",
        "evidence": "Demonstration record. Usefulness survey response.",
    },
    3: {
        "phase": "Assisted trial",
        "criterion": "The system is used on the farm with expert support present. Outputs are inspected before any operational decision is acted on.",
        "evidence": "Trial logs showing expert presence. Decision inspection records.",
    },
    4: {
        "phase": "Supervised use",
        "criterion": "The system is used in routine operations with intermittent expert support. The practitioner can identify situations in which it should not be trusted.",
        "evidence": "Usage logs with occasional support events. Practitioner correctly states known failure cases.",
    },
    5: {
        "phase": "Conditional reliance",
        "criterion": "The practitioner relies on outputs without expert support for a pre specified, delimited subset of decisions, with documented limits of reliable operation.",
        "evidence": "Usage logs for the delimited subset. Documented operating limits.",
    },
    6: {
        "phase": "Routine reliance",
        "criterion": f"The system is the default across its full intended decision scope. Non use on an eligible occasion is the exception requiring justification. Usage should be at least {int(ROUTINE_USE_THRESHOLD * 100)} percent of eligible occasions over at least one season.",
        "evidence": "Usage logs showing routine use over at least one season.",
    },
    7: {
        "phase": "Workflow integration",
        "criterion": "Downstream processes have been restructured to assume the system's availability. Its removal would disrupt other tasks.",
        "evidence": "Workflow documentation. Evidence of dependent scheduling or processes.",
    },
    8: {
        "phase": "Calibrated autonomy",
        "criterion": "Known failure modes are documented and routinely monitored. The system operates with minimal supervision within those bounds.",
        "evidence": "Failure mode register. Monitoring records. Low intervention rate.",
    },
    9: {
        "phase": "Stable integration",
        "criterion": "Stable, multi season use across realistic variability. Usage persists despite operator turnover and equipment changes.",
        "evidence": "Multi season logs. Continuity across staffing and equipment changes.",
    },
}


@dataclass
class TalResult:
    dimension_scores: Dict[str, float]
    exact_minimum: float
    soft_minimum: float
    candidate_level: int
    observed_level_cap: Optional[int]
    final_level: int
    binding_dimensions: List[str]
    cronbach_alpha: Dict[str, Optional[float]]
    alpha_pass: Dict[str, Optional[bool]]
    auditor_kappa: Optional[float]
    kappa_pass: Optional[bool]
    bootstrap_score_ci: Optional[Tuple[float, float]]
    bootstrap_level_ci: Optional[Tuple[int, int]]
    warnings: List[str]
    diagnostic_notes: Dict[str, str]
    item_agreement: Dict[str, Dict[str, object]]


def likert_to_unit(value: float) -> float:
    """Map a 1 to 7 Likert score to [0, 1]."""
    if value < LIKERT_MIN or value > LIKERT_MAX:
        raise ValueError(f"Likert score must be in [{LIKERT_MIN}, {LIKERT_MAX}], got {value}.")
    return (float(value) - 1.0) / 6.0


def parse_likert_value(raw: str, label: str = "Likert response") -> int:
    """Parse and validate a whole number Likert response."""
    text_value = str(raw).strip()
    try:
        numeric_value = float(text_value)
    except ValueError as exc:
        raise ValueError(f"{label} must be a whole number from {LIKERT_MIN} to {LIKERT_MAX}, got {raw}.") from exc

    if not numeric_value.is_integer():
        raise ValueError(f"{label} must be a whole number from {LIKERT_MIN} to {LIKERT_MAX}, got {raw}.")

    integer_value = int(numeric_value)
    if integer_value < LIKERT_MIN or integer_value > LIKERT_MAX:
        raise ValueError(f"{label} must be a whole number from {LIKERT_MIN} to {LIKERT_MAX}, got {raw}.")

    return integer_value


def parse_tal_level(raw: str, label: str = "TAL level") -> int:
    """Parse and validate a whole number TAL level."""
    text_value = str(raw).strip()
    try:
        numeric_value = float(text_value)
    except ValueError as exc:
        raise ValueError(f"{label} must be a whole number from 1 to 9, got {raw}.") from exc

    if not numeric_value.is_integer():
        raise ValueError(f"{label} must be a whole number from 1 to 9, got {raw}.")

    integer_value = int(numeric_value)
    if integer_value < 1 or integer_value > 9:
        raise ValueError(f"{label} must be a whole number from 1 to 9, got {raw}.")

    return integer_value


def mean(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("Cannot compute mean of an empty sequence.")
    return sum(values) / len(values)


def discretise(score: float) -> int:
    """Map a [0, 1] score to TAL level 1 to 9 by the specified bins."""
    if score < 0 or score > 1:
        raise ValueError(f"Score must be in [0, 1], got {score}.")
    if score >= 8.0 / 9.0:
        return 9
    level = int(math.floor(score * 9.0)) + 1
    return max(1, min(9, level))


def exact_minimum(scores: Dict[str, float]) -> float:
    missing = set(DIMENSIONS) - set(scores)
    if missing:
        raise ValueError(f"Missing dimension scores: {sorted(missing)}")
    return min(scores[d] for d in DIMENSIONS)


def soft_minimum(scores: Dict[str, float], beta: float = DEFAULT_BETA) -> float:
    if beta <= 0:
        raise ValueError("beta must be positive.")
    values = [scores[d] for d in DIMENSIONS]
    return -(1.0 / beta) * math.log(sum(math.exp(-beta * value) for value in values))


def binding_dimensions(scores: Dict[str, float], tolerance: float = 1e-12) -> List[str]:
    minimum = exact_minimum(scores)
    return [d for d in DIMENSIONS if abs(scores[d] - minimum) <= tolerance]


def cost_adjusted_usefulness(utility: float, affordability: float) -> float:
    if not 0 <= utility <= 1:
        raise ValueError("utility must be in [0, 1].")
    if not 0 <= affordability <= 1:
        raise ValueError("affordability must be in [0, 1].")
    return utility * affordability


def cronbach_alpha(matrix: Sequence[Sequence[float]]) -> Optional[float]:
    """
    Compute Cronbach alpha for rows as respondents and columns as items.

    Returns None if fewer than two items or fewer than two respondents are available,
    or if total score variance is effectively zero. With very small samples, alpha
    is mathematically fragile and should be interpreted only as a diagnostic.
    """
    rows = [list(row) for row in matrix if row]
    if len(rows) < 2:
        return None
    k = len(rows[0])
    if k < 2:
        return None
    if any(len(row) != k for row in rows):
        raise ValueError("All rows must have the same number of items for Cronbach alpha.")

    item_columns = list(zip(*rows))
    item_variances = [statistics.variance(col) for col in item_columns]
    total_scores = [sum(row) for row in rows]
    total_variance = statistics.variance(total_scores)

    eps = 1e-12
    if abs(total_variance) <= eps:
        return None

    alpha = (k / (k - 1.0)) * (1.0 - sum(item_variances) / total_variance)

    if abs(alpha) <= eps:
        return 0.0
    if abs(alpha - 1.0) <= eps:
        return 1.0
    return alpha


def cohen_kappa(rater_a: Sequence[int], rater_b: Sequence[int]) -> Optional[float]:
    """Compute unweighted Cohen kappa for two equally long rating sequences."""
    if len(rater_a) != len(rater_b):
        raise ValueError("Rater sequences must have equal length.")
    n = len(rater_a)
    if n == 0:
        return None
    categories = sorted(set(rater_a) | set(rater_b))
    observed = sum(1 for a, b in zip(rater_a, rater_b) if a == b) / n
    expected = 0.0
    for category in categories:
        pa = sum(1 for a in rater_a if a == category) / n
        pb = sum(1 for b in rater_b if b == category) / n
        expected += pa * pb
    if expected == 1.0:
        return 1.0 if observed == 1.0 else None
    return (observed - expected) / (1.0 - expected)


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        raise ValueError("Cannot compute percentile of empty sequence.")
    if not 0 <= p <= 1:
        raise ValueError("p must be in [0, 1].")
    sorted_values = sorted(values)
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = p * (len(sorted_values) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[int(position)]
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def bca_interval(
    original_stat: float,
    bootstrap_stats: Sequence[float],
    jackknife_stats: Optional[Sequence[float]] = None,
    alpha: float = 0.05,
) -> Tuple[float, float]:
    """
    Bias corrected and accelerated bootstrap interval.

    If jackknife statistics are not supplied or NormalDist is unavailable,
    this function falls back to the ordinary percentile interval.
    """
    if not bootstrap_stats:
        raise ValueError("bootstrap_stats cannot be empty.")
    if NormalDist is None or not jackknife_stats or len(jackknife_stats) < 2:
        return percentile(bootstrap_stats, alpha / 2), percentile(bootstrap_stats, 1 - alpha / 2)

    nd = NormalDist()
    eps = 1e-12
    proportion_less = sum(1 for stat in bootstrap_stats if stat < original_stat) / len(bootstrap_stats)
    proportion_less = min(max(proportion_less, eps), 1 - eps)
    z0 = nd.inv_cdf(proportion_less)

    jack_mean = mean(jackknife_stats)
    numerator = sum((jack_mean - stat) ** 3 for stat in jackknife_stats)
    denominator = 6.0 * (sum((jack_mean - stat) ** 2 for stat in jackknife_stats) ** 1.5)
    acceleration = 0.0 if denominator == 0 else numerator / denominator

    def adjusted_percentile(prob: float) -> float:
        z = nd.inv_cdf(prob)
        denominator_inner = 1.0 - acceleration * (z0 + z)
        if abs(denominator_inner) < eps:
            return prob
        adjusted_z = z0 + (z0 + z) / denominator_inner
        adjusted = nd.cdf(adjusted_z)
        return min(max(adjusted, 0.0), 1.0)

    lower_p = adjusted_percentile(alpha / 2)
    upper_p = adjusted_percentile(1 - alpha / 2)
    return percentile(bootstrap_stats, lower_p), percentile(bootstrap_stats, upper_p)


def item_ids_for_mode(usefulness_mode: str) -> Dict[str, List[str]]:
    if usefulness_mode not in {"cost_adjusted", "direct"}:
        raise ValueError("usefulness_mode must be cost_adjusted or direct.")
    result = {
        "E": [item["id"] for item in QUESTIONNAIRE["E"]],
        "T": [item["id"] for item in QUESTIONNAIRE["T"]],
        "R": [item["id"] for item in QUESTIONNAIRE["R"]],
        "W": [item["id"] for item in QUESTIONNAIRE["W"]],
    }
    if usefulness_mode == "direct":
        result["U"] = [item["id"] for item in QUESTIONNAIRE["direct_usefulness"]]
    else:
        result["utility"] = [item["id"] for item in QUESTIONNAIRE["utility"]]
        result["affordability"] = [item["id"] for item in QUESTIONNAIRE["affordability"]]
    return result


def respondent_dimension_scores(row: Dict[str, float], usefulness_mode: str = "direct") -> Dict[str, float]:
    ids = item_ids_for_mode(usefulness_mode)
    scores: Dict[str, float] = {}
    if usefulness_mode == "direct":
        scores["U"] = mean([likert_to_unit(row[item_id]) for item_id in ids["U"]])
    else:
        utility = mean([likert_to_unit(row[item_id]) for item_id in ids["utility"]])
        affordability = mean([likert_to_unit(row[item_id]) for item_id in ids["affordability"]])
        scores["U"] = cost_adjusted_usefulness(utility, affordability)
    for dimension in ["E", "T", "R", "W"]:
        scores[dimension] = mean([likert_to_unit(row[item_id]) for item_id in ids[dimension]])
    return scores


def aggregate_dimension_scores(rows: Sequence[Dict[str, float]], usefulness_mode: str = "direct") -> Dict[str, float]:
    if not rows:
        raise ValueError("At least one respondent row is required.")
    per_respondent = [respondent_dimension_scores(row, usefulness_mode) for row in rows]
    return {dimension: mean([scores[dimension] for scores in per_respondent]) for dimension in DIMENSIONS}


def alpha_item_counts(usefulness_mode: str = "direct") -> Dict[str, int]:
    ids = item_ids_for_mode(usefulness_mode)
    counts: Dict[str, int] = {}
    if usefulness_mode == "direct":
        counts["U"] = len(ids["U"])
    else:
        counts["utility_items"] = len(ids["utility"])
        counts["affordability_items"] = len(ids["affordability"])
        counts["U"] = 0
    for dimension in ["E", "T", "R", "W"]:
        counts[dimension] = len(ids[dimension])
    return counts


def alpha_by_dimension(rows: Sequence[Dict[str, float]], usefulness_mode: str = "direct") -> Dict[str, Optional[float]]:
    ids = item_ids_for_mode(usefulness_mode)
    result: Dict[str, Optional[float]] = {}

    if usefulness_mode == "direct":
        result["U"] = None
    else:
        result["utility_items"] = None
        result["affordability_items"] = None
        result["U"] = None

    for dimension in ["E", "T", "R", "W"]:
        result[dimension] = None

    if len(rows) < 5:
        return result

    if usefulness_mode == "direct":
        u_matrix = [[likert_to_unit(row[item_id]) for item_id in ids["U"]] for row in rows]
        result["U"] = cronbach_alpha(u_matrix)
    else:
        utility_matrix = [[likert_to_unit(row[item_id]) for item_id in ids["utility"]] for row in rows]
        affordability_matrix = [[likert_to_unit(row[item_id]) for item_id in ids["affordability"]] for row in rows]
        result["utility_items"] = cronbach_alpha(utility_matrix)
        result["affordability_items"] = cronbach_alpha(affordability_matrix)

    for dimension in ["E", "T", "R", "W"]:
        matrix = [[likert_to_unit(row[item_id]) for item_id in ids[dimension]] for row in rows]
        result[dimension] = cronbach_alpha(matrix)
    return result


def item_agreement_diagnostics(rows: Sequence[Dict[str, float]], usefulness_mode: str = "direct") -> Dict[str, Dict[str, object]]:
    """Return simple item agreement diagnostics that are easier to interpret with small samples."""
    ids = item_ids_for_mode(usefulness_mode)
    diagnostics: Dict[str, Dict[str, object]] = {}

    dimension_to_ids: Dict[str, List[str]] = {}
    if usefulness_mode == "direct":
        dimension_to_ids["U"] = ids["U"]
    for dimension in ["E", "T", "R", "W"]:
        dimension_to_ids[dimension] = ids[dimension]

    for dimension, item_ids in dimension_to_ids.items():
        if len(item_ids) != 2 or not rows:
            continue
        item_1 = [float(row[item_ids[0]]) for row in rows]
        item_2 = [float(row[item_ids[1]]) for row in rows]
        differences = [abs(a - b) for a, b in zip(item_1, item_2)]
        large_count = sum(1 for diff in differences if diff >= 2)
        diagnostics[dimension] = {
            "items": item_ids,
            "respondents": len(rows),
            "item_1_mean_likert": round(mean(item_1), 3),
            "item_2_mean_likert": round(mean(item_2), 3),
            "mean_absolute_item_difference_likert": round(mean(differences), 3),
            "responses_with_difference_at_least_2": large_count,
            "interpretation": interpret_item_agreement(mean(differences), large_count, len(rows)),
        }
    return diagnostics


def interpret_item_agreement(mean_difference: float, large_count: int, respondent_count: int) -> str:
    if respondent_count == 0:
        return "not available"
    large_share = large_count / respondent_count
    if mean_difference < 0.75 and large_count == 0:
        return "items are closely aligned in this sample"
    if mean_difference <= 1.25 and large_share <= 0.25:
        return "items are mostly aligned, but inspect individual differences"
    return "items diverge in this sample, so interpret this dimension with caution"


def bootstrap_ci(
    rows: Sequence[Dict[str, float]],
    usefulness_mode: str = "cost_adjusted",
    replicates: int = DEFAULT_BOOTSTRAP_REPLICATES,
    seed: Optional[int] = 1234,
) -> Tuple[Tuple[float, float], Tuple[int, int]]:
    """
    Bootstrap respondents with replacement.

    The statistic is the exact minimum of the aggregate dimension vector.
    Jackknife statistics are included so BCa can be used where possible.
    """
    if replicates <= 0:
        raise ValueError("replicates must be positive.")
    n = len(rows)
    if n < 2:
        raise ValueError("At least two respondents are required for bootstrap intervals.")

    rng = random.Random(seed)
    original_scores = aggregate_dimension_scores(rows, usefulness_mode)
    original_stat = exact_minimum(original_scores)

    bootstrap_stats = []
    for _ in range(replicates):
        sample = [rows[rng.randrange(n)] for _ in range(n)]
        sample_scores = aggregate_dimension_scores(sample, usefulness_mode)
        bootstrap_stats.append(exact_minimum(sample_scores))

    jackknife_stats = []
    for i in range(n):
        jackknife_sample = [row for j, row in enumerate(rows) if j != i]
        jackknife_scores = aggregate_dimension_scores(jackknife_sample, usefulness_mode)
        jackknife_stats.append(exact_minimum(jackknife_scores))

    score_ci = bca_interval(original_stat, bootstrap_stats, jackknife_stats, alpha=0.05)
    level_ci = (discretise(score_ci[0]), discretise(score_ci[1]))
    return score_ci, level_ci


def evaluate(
    rows: Sequence[Dict[str, float]],
    usefulness_mode: str = "direct",
    observed_level_cap: Optional[int] = None,
    auditor1_levels: Optional[Sequence[int]] = None,
    auditor2_levels: Optional[Sequence[int]] = None,
    beta: float = DEFAULT_BETA,
    bootstrap_replicates: int = 0,
    seed: Optional[int] = 1234,
) -> TalResult:
    scores = aggregate_dimension_scores(rows, usefulness_mode)
    minimum = exact_minimum(scores)
    soft = soft_minimum(scores, beta=beta)
    candidate = discretise(minimum)

    if observed_level_cap is not None:
        if observed_level_cap < 1 or observed_level_cap > 9:
            raise ValueError("observed_level_cap must be between 1 and 9.")
        final = min(candidate, observed_level_cap)
    else:
        final = candidate

    alpha_values = alpha_by_dimension(rows, usefulness_mode)
    alpha_pass = {
        key: None if value is None else value >= CRONBACH_ALPHA_THRESHOLD
        for key, value in alpha_values.items()
    }

    kappa = None
    kappa_pass = None
    if auditor1_levels is not None and auditor2_levels is not None:
        kappa = cohen_kappa(auditor1_levels, auditor2_levels)
        kappa_pass = None if kappa is None else kappa >= COHEN_KAPPA_THRESHOLD

    score_ci = None
    level_ci = None
    if bootstrap_replicates > 0 and len(rows) >= 2:
        score_ci, level_ci = bootstrap_ci(rows, usefulness_mode, bootstrap_replicates, seed)

    item_agreement = item_agreement_diagnostics(rows, usefulness_mode)

    diagnostic_notes: Dict[str, str] = {}
    item_counts = alpha_item_counts(usefulness_mode)
    for key, value in alpha_values.items():
        if value is None:
            if len(rows) < 5:
                diagnostic_notes[f"cronbach_alpha.{key}"] = "not calculated because fewer than 5 practitioner responses were provided"
                diagnostic_notes[f"alpha_pass.{key}"] = "not applicable because Cronbach alpha was not calculated"
            elif item_counts.get(key, 0) < 2:
                diagnostic_notes[f"cronbach_alpha.{key}"] = "not applicable because this construct currently contains fewer than two questionnaire items"
                diagnostic_notes[f"alpha_pass.{key}"] = "not applicable because Cronbach alpha was not calculated"
            else:
                diagnostic_notes[f"cronbach_alpha.{key}"] = "not applicable because the response variance was insufficient for Cronbach alpha"
                diagnostic_notes[f"alpha_pass.{key}"] = "not applicable because Cronbach alpha was not calculated"
    if usefulness_mode == "cost_adjusted":
        diagnostic_notes["cronbach_alpha.U"] = "not applicable because U is calculated as utility * affordability rather than as a direct multi item scale"
        diagnostic_notes["alpha_pass.U"] = "not applicable because Cronbach alpha was not calculated for computed U"
    if kappa is None:
        diagnostic_notes["auditor_kappa"] = "not applicable because two independent auditor rating sequences were not provided"
        diagnostic_notes["kappa_pass"] = "not applicable because Cohen kappa was not calculated"
    if score_ci is None:
        if bootstrap_replicates <= 0:
            diagnostic_notes["bootstrap_score_ci"] = "not calculated because bootstrap replicates were set to 0"
            diagnostic_notes["bootstrap_level_ci"] = "not calculated because bootstrap replicates were set to 0"
        elif len(rows) < 2:
            diagnostic_notes["bootstrap_score_ci"] = "not applicable because at least two practitioner responses are required for bootstrap intervals"
            diagnostic_notes["bootstrap_level_ci"] = "not applicable because at least two practitioner responses are required for bootstrap intervals"

    warnings = []
    if len(rows) < 5:
        warnings.append("Cronbach alpha was not calculated because fewer than 5 practitioner responses were provided. Use item agreement diagnostics instead.")
    elif len(rows) < 10:
        warnings.append("Cronbach alpha is based on fewer than 10 practitioner responses and should be treated as exploratory.")
    if soft > minimum + 1e-10:
        warnings.append("Soft minimum exceeded the exact minimum. This should not happen for the specified formula.")
    for key, value in alpha_values.items():
        if value is not None and value < CRONBACH_ALPHA_THRESHOLD:
            warnings.append(f"Cronbach alpha for {key} is below {CRONBACH_ALPHA_THRESHOLD:.2f}.")
    if kappa is not None and kappa < COHEN_KAPPA_THRESHOLD:
        warnings.append(f"Cohen kappa is below {COHEN_KAPPA_THRESHOLD:.2f}.")
    if observed_level_cap is not None and observed_level_cap < candidate:
        warnings.append(f"Numerical candidate TAL {candidate} was capped at TAL {observed_level_cap} by the verifiability constraint.")

    return TalResult(
        dimension_scores=scores,
        exact_minimum=minimum,
        soft_minimum=soft,
        candidate_level=candidate,
        observed_level_cap=observed_level_cap,
        final_level=final,
        binding_dimensions=binding_dimensions(scores),
        cronbach_alpha=alpha_values,
        alpha_pass=alpha_pass,
        auditor_kappa=kappa,
        kappa_pass=kappa_pass,
        bootstrap_score_ci=score_ci,
        bootstrap_level_ci=level_ci,
        warnings=warnings,
        diagnostic_notes=diagnostic_notes,
        item_agreement=item_agreement,
    )


def read_csv_rows(path: Path) -> List[Dict[str, float]]:
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("CSV file has no header.")
        rows: List[Dict[str, float]] = []
        for row_number, row in enumerate(reader, start=2):
            if all(value is None or str(value).strip() == "" for value in row.values()):
                continue
            converted: Dict[str, float] = {}
            for key, value in row.items():
                if key is None or key.strip() == "":
                    continue
                if value is None or str(value).strip() == "":
                    continue
                try:
                    converted[key] = parse_likert_value(value, f"Value in column {key} at row {row_number}")
                except ValueError as exc:
                    raise ValueError(str(exc)) from exc
            rows.append(converted)
    return rows


def combined_columns() -> List[str]:
    ids_direct = item_ids_for_mode("direct")
    ids_cost = item_ids_for_mode("cost_adjusted")
    return (
        ids_direct["U"]
        + ids_cost["utility"]
        + ids_cost["affordability"]
        + ids_direct["E"]
        + ids_direct["T"]
        + ids_direct["R"]
        + ids_direct["W"]
    )


def write_template(path: Path, usefulness_mode: str = "direct") -> None:
    """Write one combined template that supports both direct and cost_adjusted mode."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(combined_columns())


def write_example_responses(path: Path) -> None:
    """Write one combined example file. The script uses only the columns needed for the selected mode."""
    columns = combined_columns()
    rows = [
        {"U_1": 6, "U_2": 6, "utility_1": 6, "affordability_1": 6, "E_1": 6, "E_2": 5, "T_1": 5, "T_2": 5, "R_1": 6, "R_2": 5, "W_1": 5, "W_2": 6},
        {"U_1": 5, "U_2": 5, "utility_1": 5, "affordability_1": 5, "E_1": 5, "E_2": 5, "T_1": 5, "T_2": 4, "R_1": 5, "R_2": 5, "W_1": 5, "W_2": 5},
        {"U_1": 6, "U_2": 5, "utility_1": 6, "affordability_1": 6, "E_1": 6, "E_2": 6, "T_1": 6, "T_2": 5, "R_1": 6, "R_2": 6, "W_1": 6, "W_2": 5},
        {"U_1": 4, "U_2": 5, "utility_1": 4, "affordability_1": 4, "E_1": 5, "E_2": 4, "T_1": 4, "T_2": 4, "R_1": 4, "R_2": 5, "W_1": 4, "W_2": 4},
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def print_questionnaire(usefulness_mode: str = "direct") -> None:
    print("TAL questionnaire")
    print("Likert scale: 1 strongly disagree, 7 strongly agree")
    if usefulness_mode == "cost_adjusted":
        print("Important for affordability items: high agreement means the required cost and effort are manageable, so higher values increase cost adjusted usefulness.")
    print()
    if usefulness_mode == "cost_adjusted":
        sections = ["utility", "affordability", "E", "T", "R", "W"]
    else:
        sections = ["direct_usefulness", "E", "T", "R", "W"]
    for section in sections:
        print(section)
        for item in QUESTIONNAIRE[section]:
            print(f"  {item['id']}: {item['text']}")
        print()


def interactive(usefulness_mode: str = "direct", beta: float = DEFAULT_BETA, bootstrap_replicates: Optional[int] = None) -> None:
    print("Manual TAL response entry")
    print("Enter whole numbers from 1 to 7 for each questionnaire item.")
    print("1 means strongly disagree. 7 means strongly agree.")
    print()
    respondent_count = int(input("Number of practitioner respondents: ").strip())
    if respondent_count < 1:
        raise ValueError("At least one respondent is required.")

    ids = item_ids_for_mode(usefulness_mode)
    if usefulness_mode == "cost_adjusted":
        ordered_ids = ids["utility"] + ids["affordability"] + ids["E"] + ids["T"] + ids["R"] + ids["W"]
        id_to_text = {item["id"]: item["text"] for section in ["utility", "affordability", "E", "T", "R", "W"] for item in QUESTIONNAIRE[section]}
    else:
        ordered_ids = ids["U"] + ids["E"] + ids["T"] + ids["R"] + ids["W"]
        id_to_text = {item["id"]: item["text"] for section in ["direct_usefulness", "E", "T", "R", "W"] for item in QUESTIONNAIRE[section]}

    if usefulness_mode == "cost_adjusted":
        print("Reminder: affordability items are positive items. A 7 means the required cost and effort are very manageable and will support U strongly.")

    rows = []
    for respondent_index in range(respondent_count):
        print(f"Respondent {respondent_index + 1}")
        row: Dict[str, float] = {}
        for item_id in ordered_ids:
            while True:
                raw = input(f"{item_id}  {id_to_text[item_id]}  [1 to 7]: ").strip()
                try:
                    value = parse_likert_value(raw, item_id)
                    row[item_id] = value
                    break
                except ValueError as exc:
                    print(exc)
        rows.append(row)

    if bootstrap_replicates is None:
        bootstrap_replicates = ask_bootstrap_replicates(len(rows))

    result = evaluate(
        rows,
        usefulness_mode=usefulness_mode,
        observed_level_cap=None,
        beta=beta,
        bootstrap_replicates=bootstrap_replicates,
    )
    print_result(result)


def parse_level_sequence(raw: Optional[str]) -> Optional[List[int]]:
    if raw is None or raw.strip() == "":
        return None
    values = [parse_tal_level(part.strip(), "Auditor level") for part in raw.split(",") if part.strip()]
    return values


def display_value(result: TalResult, key: str, value):
    if value is not None:
        return value
    return result.diagnostic_notes.get(key, "not applicable")


def result_as_display_dict(result: TalResult) -> Dict[str, object]:
    raw = asdict(result)
    for key, value in list(raw.get("cronbach_alpha", {}).items()):
        raw["cronbach_alpha"][key] = display_value(result, f"cronbach_alpha.{key}", value)
    for key, value in list(raw.get("alpha_pass", {}).items()):
        raw["alpha_pass"][key] = display_value(result, f"alpha_pass.{key}", value)
    raw["auditor_kappa"] = display_value(result, "auditor_kappa", raw.get("auditor_kappa"))
    raw["kappa_pass"] = display_value(result, "kappa_pass", raw.get("kappa_pass"))
    raw["bootstrap_score_ci"] = display_value(result, "bootstrap_score_ci", raw.get("bootstrap_score_ci"))
    raw["bootstrap_level_ci"] = display_value(result, "bootstrap_level_ci", raw.get("bootstrap_level_ci"))
    return raw


def print_result(result: TalResult) -> None:
    print()
    print("DETAILED TAL CALCULATION")
    print("=" * 60)
    print(f"Exact minimum score: {result.exact_minimum:.4f}")
    print(f"Smooth diagnostic soft minimum: {result.soft_minimum:.4f}")
    print(f"Binding dimension: {', '.join(result.binding_dimensions)}")
    print()

    print("Dimension scores")
    for dimension, value in result.dimension_scores.items():
        print(f"  {dimension}  {DIMENSIONS[dimension]}  {value:.4f}")
    print()

    print("Reliability and item diagnostics")
    for key, value in result.cronbach_alpha.items():
        shown = display_value(result, f"cronbach_alpha.{key}", value)
        if isinstance(shown, float):
            print(f"  Cronbach alpha for {key}: {shown:.4f}")
        else:
            print(f"  Cronbach alpha for {key}: {shown}")

    if result.item_agreement:
        print()
        print("  Small sample item agreement checks")
        for dimension, diag in result.item_agreement.items():
            item_names = ", ".join(str(x) for x in diag.get("items", []))
            print(f"  {dimension}  {item_names}")
            print(f"    item means: {diag['item_1_mean_likert']} and {diag['item_2_mean_likert']} on the 1 to 7 scale")
            print(f"    mean absolute item difference: {diag['mean_absolute_item_difference_likert']}")
            print(f"    responses differing by 2 or more points: {diag['responses_with_difference_at_least_2']} of {diag['respondents']}")
            print(f"    interpretation: {diag['interpretation']}")

    if result.auditor_kappa is not None:
        print(f"  Cohen kappa: {result.auditor_kappa:.4f}")
    else:
        print(f"  Cohen kappa: {display_value(result, 'auditor_kappa', None)}")

    if result.bootstrap_score_ci is not None:
        lo, hi = result.bootstrap_score_ci
        level_lo, level_hi = result.bootstrap_level_ci or (None, None)
        print(f"  Bootstrap 95 percent CI for score: [{lo:.4f}, {hi:.4f}]")
        print(f"  Bootstrap 95 percent CI for TAL level: [{level_lo}, {level_hi}]")
    else:
        print(f"  Bootstrap score interval: {display_value(result, 'bootstrap_score_ci', None)}")

    if result.warnings:
        print()
        print("Warnings")
        for warning in result.warnings:
            print(f"  {warning}")

    print()
    print("=" * 60)
    print("FINAL TAL RESULT")
    print("=" * 60)
    print(f"TAL {result.final_level}  {TAL_LEVELS[result.final_level]['phase']}")
    print(f"Numerical candidate level: TAL {result.candidate_level}")
    if result.observed_level_cap is not None:
        print(f"Verifiability cap: TAL {result.observed_level_cap}")
    print(f"Aggregate score: {result.exact_minimum:.4f}")
    print(f"Binding dimension: {', '.join(result.binding_dimensions)}")
    if result.bootstrap_level_ci is not None:
        lo, hi = result.bootstrap_level_ci
        print(f"Bootstrap TAL interval: [{lo}, {hi}]")
    print("=" * 60)


def default_template_path() -> Path:
    return Path(__file__).resolve().parent / DEFAULT_COMBINED_TEMPLATE_FILENAME


def default_example_path() -> Path:
    return Path(__file__).resolve().parent / DEFAULT_COMBINED_EXAMPLE_FILENAME


def ensure_default_files() -> Dict[str, Path]:
    """Return the expected default file paths without creating or exporting files automatically."""
    template_path = default_template_path()
    example_path = default_example_path()
    return {
        "template": template_path,
        "example": example_path,
    }


def ensure_default_template() -> Path:
    return ensure_default_files()["template"]


def required_columns_for_mode(usefulness_mode: str) -> List[str]:
    ids = item_ids_for_mode(usefulness_mode)
    if usefulness_mode == "direct":
        return ids["U"] + ids["E"] + ids["T"] + ids["R"] + ids["W"]
    return ids["utility"] + ids["affordability"] + ids["E"] + ids["T"] + ids["R"] + ids["W"]


def validate_csv_columns(rows: Sequence[Dict[str, float]], usefulness_mode: str) -> None:
    if not rows:
        return
    required = required_columns_for_mode(usefulness_mode)
    for row_index, row in enumerate(rows, start=2):
        missing = [column for column in required if column not in row]
        if missing:
            if usefulness_mode == "cost_adjusted":
                raise ValueError(
                    "The selected CSV is missing required values for cost_adjusted mode at row "
                    + str(row_index)
                    + ". Required columns are: "
                    + ", ".join(required)
                    + ". The same combined CSV may also contain U_1 and U_2, but cost_adjusted mode specifically needs utility_1 and affordability_1."
                )
            raise ValueError(
                "The selected CSV is missing required values for direct mode at row "
                + str(row_index)
                + ". Required columns are: "
                + ", ".join(required)
                + ". The same combined CSV may also contain utility_1 and affordability_1, but direct mode specifically needs U_1 and U_2."
            )


def ask_response_csv_path() -> Path:
    files = ensure_default_files()
    print("CSV response file")
    print(f"Combined example response file path: {files['example']}")
    print(f"Combined empty template path: {files['template']}")
    print("The same CSV can contain all columns. The script will use only the columns needed for your selected mode.")
    print("1  Use the default combined example response file")
    print("2  Enter a different CSV file path")
    choice = input("Choose CSV source [1 or 2]: ").strip() or "1"

    if choice == "1":
        if not files["example"].exists():
            raise ValueError("The default combined example response file was not found. Place tal_combined_positive_example_4_responses.csv in the same folder as this script, or choose option 2 and enter another CSV path.")
        return files["example"]

    if choice == "2":
        custom_raw = input("Paste the full path to your CSV response file: ").strip()
        if not custom_raw:
            raise ValueError("A CSV path is required after choosing option 2.")
        custom_path = Path(custom_raw)
        if not custom_path.exists():
            script_folder_path = Path(__file__).resolve().parent / custom_path
            if script_folder_path.exists():
                custom_path = script_folder_path
        return custom_path

    raise ValueError("CSV source must be 1 or 2.")


def ask_usefulness_mode() -> str:
    print("Usefulness scoring mode")
    print("Press Enter for direct. This uses the two positive usefulness questions U_1 and U_2 from the questionnaire.")
    print("Type cost_adjusted only if you explicitly want U = operational utility * affordability.")
    print("In cost_adjusted mode, a high score on the affordability item means the cost and effort are manageable and increases U.")
    mode = input("Choose usefulness mode [direct/cost_adjusted]: ").strip() or "direct"
    if mode not in {"cost_adjusted", "direct"}:
        raise ValueError("Usefulness mode must be cost_adjusted or direct.")
    return mode


def ask_beta() -> float:
    print("Soft minimum beta")
    print("Press Enter for 10.0. This only affects the smooth diagnostic soft minimum. The reported TAL level uses the exact minimum.")
    raw = input(f"Choose beta value [{DEFAULT_BETA}]: ").strip()
    beta = float(raw) if raw else DEFAULT_BETA
    if beta <= 0:
        raise ValueError("Beta must be greater than 0.")
    return beta




def ask_bootstrap_replicates(respondent_count: Optional[int] = None) -> int:
    print("Bootstrap confidence interval")
    print("This estimates how stable the TAL score is across practitioner respondents.")
    if respondent_count is not None and respondent_count < 2:
        print("Bootstrap is skipped because at least two practitioner responses are required.")
        return 0
    print("Enter 0 for no interval. Enter 10000 for the recommended full bootstrap run when you have multiple respondents.")
    raw = input("Bootstrap replicates [0 or 10000]: ").strip()
    value = int(raw) if raw else 0
    if value < 0:
        raise ValueError("Bootstrap replicates must be 0 or a positive whole number.")
    return value

def pycharm_menu() -> None:
    """Run TAL tool from an interactive menu when no command line arguments are supplied."""
    files = ensure_default_files()
    print("TAL Evaluation Tool")
    example_status = "found" if files["example"].exists() else "not found"
    template_status = "found" if files["template"].exists() else "not found"
    print(f"Combined example CSV: {files['example']} ({example_status})")
    print(f"Combined template CSV: {files['template']} ({template_status})")
    print("Choose what you want to do")
    print("1  Show the TAL questionnaire items without entering responses")
    print("2  Enter responses manually in the PyCharm console")
    print("3  Evaluate an existing CSV response file")
    print("4  Create an empty CSV template for data collection")
    print("5  Exit")
    choice = input("Enter the number of your choice [1 to 5]: ").strip()

    if choice == "1":
        mode = ask_usefulness_mode()
        print_questionnaire(mode)
        return

    if choice == "2":
        mode = ask_usefulness_mode()
        beta = ask_beta()
        interactive(mode, beta)
        return

    if choice == "3":
        print("CSV evaluation")
        mode = ask_usefulness_mode()
        csv_path = ask_response_csv_path()
        rows = read_csv_rows(csv_path)
        if not rows:
            print("No filled response rows were found in the selected CSV file.")
            print("Fill the template with one row per practitioner respondent, save it, and run the CSV evaluation again.")
            print("Alternatively, choose CSV source option 2 and enter the path to a different filled CSV file.")
            return
        validate_csv_columns(rows, mode)
        bootstrap = ask_bootstrap_replicates(len(rows))
        result = evaluate(
            rows,
            usefulness_mode=mode,
            observed_level_cap=None,
            bootstrap_replicates=bootstrap,
        )
        print_result(result)
        return

    if choice == "4":
        print("CSV template")
        mode = ask_usefulness_mode()
        files = ensure_default_files()
        default_path = files["template"]
        print(f"Default combined template: {default_path}")
        print("This template contains all columns for both direct and cost_adjusted mode.")
        print("1  Use or recreate the default template")
        print("2  Create a template at a different path")
        template_choice = input("Choose template option [1 or 2]: ").strip() or "1"
        if template_choice == "1":
            write_template(default_path, mode)
            print(f"Default template written to {default_path}")
            return
        if template_choice == "2":
            output_raw = input("Paste the output path for the CSV template: ").strip()
            if not output_raw:
                raise ValueError("An output path is required after choosing option 2.")
            output_path = Path(output_raw)
            write_template(output_path, mode)
            print(f"Template written to {output_path}")
            return
        raise ValueError("Template option must be 1 or 2.")

    if choice == "5":
        print("Exit")
        return

    print("Invalid choice")


def main() -> None:
    if len(sys.argv) == 1:
        try:
            pycharm_menu()
        except Exception as exc:
            print(f"Error: {exc}")
        return

    parser = argparse.ArgumentParser(description="Technology Acceptance Level evaluation tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    q_parser = subparsers.add_parser("questions", help="Print the TAL questionnaire")
    q_parser.add_argument("--usefulness-mode", choices=["cost_adjusted", "direct"], default="direct")

    t_parser = subparsers.add_parser("template", help="Create a CSV template")
    t_parser.add_argument("output", type=Path)
    t_parser.add_argument("--usefulness-mode", choices=["cost_adjusted", "direct"], default="direct")

    i_parser = subparsers.add_parser("interactive", help="Run an interactive TAL questionnaire")
    i_parser.add_argument("--usefulness-mode", choices=["cost_adjusted", "direct"], default="direct")
    i_parser.add_argument("--beta", type=float, default=DEFAULT_BETA)

    c_parser = subparsers.add_parser("csv", help="Evaluate TAL from a CSV file")
    c_parser.add_argument("input", type=Path)
    c_parser.add_argument("--usefulness-mode", choices=["cost_adjusted", "direct"], default="direct")
    c_parser.add_argument("--observed-level-cap", type=int, default=None)
    c_parser.add_argument("--auditor1-levels", default=None, help="Comma separated observed levels from auditor 1")
    c_parser.add_argument("--auditor2-levels", default=None, help="Comma separated observed levels from auditor 2")
    c_parser.add_argument("--beta", type=float, default=DEFAULT_BETA)
    c_parser.add_argument("--bootstrap", type=int, default=0, help="Number of bootstrap replicates. Use 10000 for the specified default.")
    c_parser.add_argument("--seed", type=int, default=1234)

    args = parser.parse_args()

    if args.command == "questions":
        print_questionnaire(args.usefulness_mode)
    elif args.command == "template":
        write_template(args.output, args.usefulness_mode)
        print(f"Template written to {args.output}")
    elif args.command == "interactive":
        interactive(args.usefulness_mode, args.beta)
    elif args.command == "csv":
        rows = read_csv_rows(args.input)
        validate_csv_columns(rows, args.usefulness_mode)
        auditor1 = parse_level_sequence(args.auditor1_levels)
        auditor2 = parse_level_sequence(args.auditor2_levels)
        result = evaluate(
            rows,
            usefulness_mode=args.usefulness_mode,
            observed_level_cap=args.observed_level_cap,
            auditor1_levels=auditor1,
            auditor2_levels=auditor2,
            beta=args.beta,
            bootstrap_replicates=args.bootstrap,
            seed=args.seed,
        )
        print_result(result)


if __name__ == "__main__":
    main()
