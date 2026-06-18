# TAL Evaluation Tool

## Brief explanation of TAL

TAL means **Technology Acceptance Level**. It is a structured way to assess how far a technology has been accepted and integrated by its intended users. The TAL score ranges from **1 to 9**, where lower levels describe early awareness or first exposure, and higher levels describe routine use, workflow integration, and stable long term use.

This tool calculates a TAL score based on practitioner responses to questionnaire items. It evaluates five dimensions:

* **U** Perceived usefulness
* **E** Ease of use under field conditions
* **T** Transparency
* **R** Reliability under changing conditions
* **W** Workflow alignment

The final TAL score is based on the weakest of these dimensions. This means that a high score in one dimension cannot compensate for a very low score in another dimension.

## Required files

Place the following files in the same folder:

```text
tal_evaluation_tool_pycharm_FIXED_v12.py
tal_combined_positive_template.csv
```

The Python script can be run directly in PyCharm.

## Starting the tool

Open the script in PyCharm and run:

```text
tal_evaluation_tool_pycharm_FIXED_v12.py
```

The tool will show a menu:

```text
1  Show the TAL questionnaire items without entering responses
2  Enter responses manually in the PyCharm console
3  Evaluate an existing CSV response file
4  Create an empty CSV template for data collection
5  Exit
```

## Option 1: Show questionnaire items

Choose option `1` if you only want to inspect the questionnaire items.

The tool asks for the usefulness scoring mode:

```text
direct
cost_adjusted
```

Use `direct` as the default mode unless you explicitly want to calculate usefulness as a combination of utility and affordability.

## Option 2: Enter responses manually

Choose option `2` if you want to enter practitioner responses directly in the PyCharm console.

The tool will ask:

```text
Choose usefulness mode [direct/cost_adjusted]
Choose beta value
Number of practitioner respondents
```

For each respondent, enter Likert values from **1 to 7**.

```text
1 = strongly disagree
7 = strongly agree
```

The tool checks invalid values automatically. For example, if you enter `88`, it will ask again.

After all responses are entered, the tool asks for bootstrap replicates.

For testing, enter:

```text
0
```

For a full uncertainty interval, enter:

```text
10000
```

With very few respondents, bootstrap intervals should only be interpreted cautiously.

## Option 3: Evaluate an existing CSV file

Choose option `3` if you want to calculate TAL from a CSV file.

The CSV file should contain one row per practitioner respondent.

The combined CSV format supports both scoring modes:

```text
U_1,U_2,utility_1,affordability_1,E_1,E_2,T_1,T_2,R_1,R_2,W_1,W_2
```

If you choose `direct`, the script uses these columns:

```text
U_1,U_2,E_1,E_2,T_1,T_2,R_1,R_2,W_1,W_2
```

If you choose `cost_adjusted`, the script uses these columns:

```text
utility_1,affordability_1,E_1,E_2,T_1,T_2,R_1,R_2,W_1,W_2
```

The unused columns may remain in the CSV file. The script ignores them.

## Option 4: Create an empty CSV template

Choose option `4` if you want the script to create a new empty CSV template.

The template contains all columns needed for both scoring modes:

```text
U_1,U_2,utility_1,affordability_1,E_1,E_2,T_1,T_2,R_1,R_2,W_1,W_2
```

Fill the file with one row per practitioner respondent. All values must be whole numbers from **1 to 7**.

## Usefulness scoring modes

### Direct mode

Direct mode uses two positive usefulness items:

```text
U_1
U_2
```

The usefulness score is calculated as the mean of these two items after mapping the Likert scale to a value between 0 and 1.

This is the recommended default mode.

### Cost adjusted mode

Cost adjusted mode uses:

```text
utility_1
affordability_1
```

Both items are positively formulated. Higher values always mean better acceptance.

The usefulness score is calculated as:

```text
U = utility * affordability
```

This means that usefulness is reduced when the system is useful but not affordable or manageable.

## How the TAL score is calculated

First, every Likert response is mapped to a value between 0 and 1.

```text
1 = 0.000
2 = 0.167
3 = 0.333
4 = 0.500
5 = 0.667
6 = 0.833
7 = 1.000
```

Then the tool calculates the five dimension scores:

```text
U, E, T, R, W
```

The final aggregate score is the minimum of these five dimensions.

Example:

```text
U = 0.70
E = 0.80
T = 0.65
R = 0.75
W = 0.90
```

The aggregate score is:

```text
0.65
```

because `T` is the weakest dimension.

The aggregate score is then mapped to TAL levels from 1 to 9.

## Final output

The most important result is printed at the end.

Example:

```text
============================================================
FINAL TAL RESULT
============================================================
TAL 5  Conditional reliance
Numerical candidate level: TAL 5
Aggregate score: 0.5185
Binding dimension: U
Bootstrap TAL interval: [4, 5]
============================================================
```

The **binding dimension** is the weakest dimension. It explains what currently limits the TAL score.

## Reliability diagnostics

The script includes reliability diagnostics, but these do not change the TAL score.

For small samples with fewer than 5 practitioner responses, Cronbach alpha is not calculated. Instead, the tool reports simple item agreement diagnostics.

These include:

```text
item means
mean absolute item difference
number of responses where the two items differ by 2 or more Likert points
plain language interpretation
```

This is more useful for small field studies than Cronbach alpha.

For 5 to 9 respondents, Cronbach alpha is calculated but marked as exploratory.

For 10 or more respondents, Cronbach alpha can be interpreted more normally, but it should still be treated as a supporting diagnostic rather than a hard decision rule.

## Important interpretation notes

The TAL score should be interpreted as a structured assessment of user acceptance and practical integration. It should not be treated as a purely objective technical performance score.

A high TAL score means that the system is not only seen as useful, but also usable, transparent, reliable, and aligned with the user’s workflow.

A low binding dimension is useful because it shows where improvement is needed before the technology can move to a higher acceptance level.

## Recommended workflow

1. Start with the example CSV to understand the structure.
2. Create a fresh template with option `4`.
3. Collect practitioner responses using the 1 to 7 Likert scale.
4. Load the filled CSV with option `3`.
5. Choose the correct scoring mode.
6. Use the final TAL result printed at the bottom.
7. Inspect the binding dimension and diagnostics to understand the limiting factors.
