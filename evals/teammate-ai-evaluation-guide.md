# DocumentsAI: AI answer-quality evaluation

Run the existing 20-question evaluation and review how well the answers are
supported by their cited documents. The results will support the final
repository, team presentation, and individual position papers.

## 1. Prepare the environment

- Use a separate local development environment with the current API code.
  Record the commit you test.
- Start Docker Desktop and configure the local API `.env` with
  `LLM_PROVIDER=openai` and a working `OPENAI_API_KEY`.
- In the app's admin Settings, select the answer provider the team agreed to
  evaluate. Record the selected provider and model in the results.

The evaluation uses OpenAI for embeddings, including when Gemini is selected
for answers. Real calls can incur API charges. Use the provided sample PDFs and
keep API keys out of messages, screenshots, and reports.

From the API folder, build and start the services, then create the local test
accounts:

```powershell
docker compose up -d --build --wait
docker compose exec api python manage.py seed_identity
```

The evaluation script assumes the default local admin and employee accounts.
If you use different seed credentials, coordinate with the team before running
it so the command can be adjusted. Use a separate local environment for the
evaluation; the seed command updates existing seed accounts if they exist.

## 2. Run the evaluation

In Git Bash, from the API folder:

```bash
bash scripts/run-eval.sh
```

The script requires Git Bash, `curl`, and a local Python command. It uploads
the sample PDFs if they are not already present, waits for processing, and asks
20 questions: 15 the documents should answer and 5 they should not answer.

Check that all five sample documents reach **Ready**. If a document fails or
the script stops, record the error and tell the team rather than treating the
run as complete. The script removes the answers it creates from the test
employee's history afterward and writes its report to `evals/results/`.

## 3. Review the answers

For each of the 15 answerable questions, compare the answer and cited page with
the source PDF. Record whether it is:

- Correct and supported.
- Partially correct or incomplete.
- Incorrect or unsupported.

Add a short note and document/page reference for each problem. A retrieval hit
means the expected source was found; it does not automatically mean the written
answer is correct.

For the five unanswerable questions, check that the system says it could not
find the answer rather than inventing one. The automated not-found metric counts
the cutoff response without an LLM call; review any other response separately.

## 4. Share the results

Send the team:

- The JSON report from `evals/results/` and the corresponding row in `runs.csv`.
- The commit, date, provider, and model used.
- Retrieval, not-found, and timing totals from the report.
- Answer-quality ratings, with notes and source pages for any failures.
- Issues that should be retested or fixed before the demo.

The current project targets are **12 of 15 retrieval hits**, **4 of 5 correct
not-found results**, and **18 of 20 answers under 30 seconds**. These are project
targets, not thresholds prescribed by the professor.

An older run achieved 13/15 retrieval hits, 5/5 not-found results, and 20/20
under 30 seconds. It used an older commit and `gpt-5-mini`; treat it as a
comparison point rather than the result for the current version.

After the first review, another team member should independently grade the 15
answers and reconcile disagreements. The timing results support the final
submission but do not replace concurrent-load and reliability benchmarks.
