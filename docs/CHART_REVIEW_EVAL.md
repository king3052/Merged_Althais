# Running the chart-review eval (Gemini now, MedGemma 2 on Saturday)

Everything here runs in **Google Cloud Shell** (the `>_` icon top-right in the console), which already has `gcloud`,
Python and your Google login. Nothing to install on your laptop. The notes are all synthetic, so no patient data is
involved.

## 0. Once per Cloud Shell session

```bash
git clone https://github.com/king3052/merged_althais.git && cd merged_althais   # or: cd merged_althais && git pull
git checkout assess
pip install --user -q -r requirements.txt
gcloud config set project althais
export AI_PROVIDER=vertex GOOGLE_CLOUD_PROJECT=althais
```

## 1. Gemini (now)

```bash
python evals/chart_review_eval.py run --backend gemini
```

It prints one line per note, saves `evals/outputs/gemini-...json`, and prints the score table. Until the coder's labels
are in, the table is scored against the levels the notes were written for and says so: a smoke test. Send the table
(or the JSON) to Claude.

## 2. MedGemma 2 on Saturday (Model Garden, about an hour, a few dollars)

1. **Set a guard first:** Billing → Budgets & alerts → create a budget of, say, $50 for project `althais` with email
   alerts. An endpoint left running bills every hour.
2. **Deploy:** Console → Vertex AI (Agent Platform) → **Model Garden** → search **MedGemma 2** → the **26B** model →
   **Deploy**. Accept the Health AI Developer Foundations terms when asked. Region `us-central1`. Take the machine it
   recommends (an 80 GB GPU for 26B at 16-bit). If that GPU has no quota, deploy **E4B** instead (much smaller GPU)
   and note which one you ran. Deploying takes 10-30 minutes.
3. **Get the address:** open the endpoint → **Sample request** (or "OpenAI-compatible" tab). Copy the base URL that
   ends in `/endpoints/<ID>` (the eval adds `/chat/completions` itself).
4. **Run:**

   ```bash
   export CHART_GCLOUD_TOKEN=1          # uses your Cloud Shell login as the bearer token
   python evals/chart_review_eval.py run --backend openai --base-url "<the base URL>" --model medgemma-2-26b
   ```

   If every note errors with 404, the URL is wrong: check the Sample request again (some endpoints use `v1beta1`).
5. **Tear down, the same night:** endpoint → **Undeploy model** → then **Delete endpoint**. Check Billing the next
   morning that the GPU line stopped.

## 3. Comparing

```bash
python evals/chart_review_eval.py score evals/outputs/<gemini file>.json
python evals/chart_review_eval.py score evals/outputs/<medgemma file>.json
```

What decides it, in this order: over- and under-coded **precision** (a wrong flag wastes coder time and is a compliance
risk), facts thrown out by the quote check (the model inventing documentation), within-one-level agreement, missed
services, then speed and cost. MedGemma only goes to production if it wins on the first two, and then on Cloud Run
with a GPU (scales to zero), not an always-on endpoint.

## Rules that don't change

- Only synthetic notes until a clinic's BAA is signed. `chart_extract` refuses a real note for a backend that isn't
  marked BAA-covered (`CHART_BACKEND_BAA=1` only for a server inside our own GCP project).
- The model returns facts with quotes. The rules in `em_engine.py` choose the level. Never the other way round.
- Don't commit model outputs made from real notes. `evals/outputs/` is for synthetic runs only.
