# Models tab: the model engineering platform

Builds small AI models a company owns. In the app: the console's **Tools > Models** (`/ops#modelengine`, billers and admins; only admins add data, build, deploy, make keys or change settings). There are three pages:

| Page | What it's for |
|---|---|
| `/models` | A chat: describe a model, attach examples, watch it train, test it, deploy it. This is what opens first |
| `/models/engine` | Everything behind it: data, experiments, benchmarks, deployments, keys, permissions. Also finds work a company pays outside AI to do again and again, and builds models for that |
| `/models/assistant` | Just the assistant, for employees |

## The chat

`studio.py` answers each message by calling the engine; `studio.html` is the page. It needs no outside AI and no key.

1. **Reads the request** with fixed rules (`intent`, `options`): the task, an accuracy to reach, a time limit, where to train, whether to deploy. If a message fits no rule, it says so. An admin who has allowed the outside model to help the assistant also lets it choose a meaning for such a message, from the same list.
2. **Looks at the file** (`fields`): which column is the input and which the answer, from what was asked, the column names and the values. When it can't tell, it asks.
3. **Plans and trains** with the engine's own queue. Text sorted into categories starts with small classifiers (seconds); values pulled out of text start with a small language model (minutes). Rounds, limits and tests are the engine's, described below.
4. **Shows the run live** (`GET /api/engine/studio/{id}/events`, server-sent events): stage, step and loss as the training process writes them.
   **See each step** on a build, or the arrow beside a model in the history, opens the fine-tune step by step (`mlcore.Trace`): the examples it had just read, its loss, how far each layer's weights had moved, 48 of the weights in every layer, and its answer to the same validation row before training and at about 15 steps. The pop-up glides between those stops; only the stops are recorded values, and the loss at every step. For a classifier each stop is one setup it tried. A GPU cloud sends this only when the build ends.
5. **Reports the held-out result**, and deploys if "Deploy if it passes" is on and every check passed. Otherwise it says which check failed.

It then understands requests such as "make it more accurate", "train a smaller version", "use this additional dataset", "show me where it makes mistakes", "retrain", "deploy version 2" and "export". Mistakes are shown from the validation rows, so the final test stays unseen. Models it can build: categories, values out of text, and short free text. Not numbers, pictures or sound.

A conversation is private to the person. Deleting it removes its messages and stops its build; its models and examples stay under Engine details.

**Sample data** (`samples.py`): medical billing denials, invoices, customer support, insurance eligibility and contract clauses, all invented by a program. Models trained on it answer only when called by name, so they never take real requests.

The rest of this page is about the engine.

## From connected AI to a model in use

1. **Connect.** Under Security and Permissions an admin adds the company's own OpenAI, Anthropic, Google or Groq key, allows redacted requests to go there, and turns on collecting. Under API Keys they make a key for each program.
2. **Point programs here.** They change the base URL to `https://<this server>/api/engine/v1` and the key. The model name stays, and requests keep going to that model.
3. **Collect** (`gateway.py`). Each request's model, tokens, time and cost are recorded. Its redacted text and answer are kept only when collecting is on.
4. **Find workloads** (`watch.py`, `mlcore.py discover`). After 40 new requests they are grouped by task name, answer shape, system prompt and topic, and a router is trained that also knows when a request fits none.
5. **Build** (`runner.py`), when an admin presses the button or, with "Build a model for a new workload" on, by itself.
6. **Deploy.** By an admin, or automatically if the admin chose that and every check passed.
7. **Route.** A request that names an outside model is answered by the company's own model when that model is sure. Otherwise it goes where the program asked.

Uploading past requests (CSV, Excel, JSON, JSON Lines, PDF, text) works too, and mixes with collected ones.

## How a build works

1. **Dataset.** Empty, cut-off, refused, duplicate and conflicting rows are set aside. Rows split 70/15/15 by a hash of the request, so a row never changes split. Training rows that nearly repeat a held-out row are dropped. The exact rows are saved, and the same rows always give the same version.
2. **Train** (`catalog.py`, `mlcore.py`). Tuned classifiers on word patterns or on MiniLM, BGE or E5 embeddings; LoRA, QLoRA and full fine-tuning of small language models; distillation into a smaller model; and a 4-bit copy of a winning language model.
3. **Find out why it falls short** (`improve.py`), from training and validation rows only:

   | Cause | Evidence | What is tried |
   |---|---|---|
   | Too few examples | Accuracy still rises with more rows, thin answers, right on seen rows but not new ones | Synthetic rows, distillation from unanswered requests |
   | Poor examples | Rows that disagree with every similar row | The dataset without them |
   | Training settings | Cut short, or the loss was still falling | More steps, other settings |
   | Wrong kind of model | Can't learn its own training rows, or another family is clearly ahead | Another family or a larger model |

4. **Stop** at the target, after the set number of rounds without a gain, or at the round, time or money limit.
5. **Test, once.** Every candidate, the outside models chosen for benchmarks and the model now in use answer the same held-out rows. The training process never receives the test answers.
6. **Decide.** Enough test rows, quality, valid answers, speed, cost, privacy and "better than the model in use" must all pass. Only the candidate chosen on the validation rows can qualify.

## Benchmarks

`providers.py` calls each company's own API with the same rows and the same instructions, and records its answers, its own token counts, the time and the cost. A model that wrote some of the reference answers itself (because its collected answers are the references) is still measured, but its score isn't part of the bar: it would be marked against itself. A benchmark cut short by an error or the spending limit is shown as unfinished and never used in a decision. Costs use list prices read on 2026-12-30 (`providers.PRICES`), without cached-token discounts; an admin can enter others. A model whose price isn't known isn't benchmarked, because the limit couldn't be kept.

Requests to Claude leave out Anthropic's optional fallback to another model, because that would score a different model.

## Whose answers may be used for training

Each connected provider has a box, off to begin with: "let us train on its answers". It should be ticked only after someone has read that provider's terms. Without it, requests are still collected, but its answers never become training answers, even if a person marks one as right. A person writes the answer under Data Sources, or a program sends the final decision to `/feedback`.

## The API

Works with OpenAI-compatible clients. Text only.

| Call | What it does |
|---|---|
| `POST /api/engine/v1/chat/completions` | `"model"` is an outside model, `"auto"`, or one of the company's own. Streaming works, but the answer is sent in one piece, because it is checked first. Tools are passed on to OpenAI and Groq models |
| `GET /api/engine/v1/models` | Models in use |
| `POST /api/engine/v1/feedback` | `{"id": "chatcmpl-12", "correct": "..."}` or `{"id": "...", "right": true}` |

`X-Althais-Restricted: true` keeps a request off outside providers. When nothing can answer reliably, the reply is error 422 `needs_human_review`, never a guess.

## What happens without anyone asking

The worker looks about twice a minute. It rebuilds a model when enough new checked examples arrive, or when the model is unsure or corrected clearly more often than when it was tested. Automatic builds stop at the monthly limit. All of this is off until an admin turns it on.

## The assistant

Answers from the company's own models, the documents a person's role may use, and connections an admin approved (today: Althais operations records, read only). It quotes its sources. With an admin's permission an outside model may write up the answer, from that material only.

## Running models yourself

**Download** gives one model; **Download everything in use** on Deployments gives all of them with the router. Both hold the files, an OpenAI-compatible server, a Dockerfile and instructions. Base models keep their own licenses and are downloaded from their publishers.

## Set up training

The app runs without this; the tab then says training is off. PyTorch needs newer versions of packages the web app pins, so it has its own environment:

```bash
python3 -m venv venv-ml
venv-ml/bin/pip install -r requirements-ml.txt
```

In a container: `docker build --build-arg MODELS=1 -f deploy/Dockerfile .` The default build leaves training out. Allow 2 CPUs and 8 GB of memory.

| Variable | Meaning |
|---|---|
| `PHI_ENC_KEY` or `KMS_KEY` | Encrypts requests, answers, datasets, documents and stored models |
| `MODEL_ENGINE_PHI_OK=1` | A person has signed off on processing patient information (see below) |
| `MODEL_ENGINE_STORE_MB` | Models up to this size are also kept, encrypted, in the database. Default 200 |
| `MODEL_ENGINE_DIR` | The working copies. Default `model_artifacts/`. A wiped disk is refilled from the database |
| `MODEL_ENGINE_PYTHON` | The Python that trains, if not `venv-ml/bin/python` |
| `MODEL_ENGINE_DISABLED=1` | No background builds in this process (`JOBS_DISABLED=1` does this too) |
| `HF_HUB_OFFLINE=1` | Use only base models that are already downloaded |

**GPU clouds** (`cloud.py`). Modal or Runpod, with the company's own account. Only language models go there. The machine gets redacted training rows and a one-time token, may send back only model weights and text files, and is closed when the build ends or fails.

## Patient information

On a live server (Cloud Run or Railway), requests and files with patient identifiers are refused until all three hold: a separate encryption key, database separation proved at startup, and `MODEL_ENGINE_PHI_OK=1`. The last is a person's decision after a privacy and security review; nothing in the code can make it. On Cloud Run, outside AI and GPU clouds are also off unless `ALLOW_UNCOVERED_AI=1`.

Automatic redaction can miss a name written in the middle of a sentence. The working copy of a model on disk isn't encrypted.

## What the numbers mean

- **Accuracy** counts only where a person supplied the right answer. Otherwise the page says the score is agreement with the current AI.
- **A model's cost** is its measured running time times the hourly rate under Security and Permissions. The $0.50 default is an assumption. Training and idle time aren't counted.
- **Saved** is what an outside model really cost for that workload at the time of each request, less the model's own cost.
- **Answered by your models** is their share of all answered requests, the AI Playground's included.
- **Invented answers**: a label outside the task's list, or an extracted value found in neither the request nor the reference answer.

## Not proved yet

- Real calls to OpenAI, Anthropic, Google or Groq. The request and reply formats follow their documentation and are tested against stand-ins; no key was available.
- How well chat-built models do on real company data. The samples are invented and easier than real text.
- A real rental from Modal or Runpod. The whole exchange is tested with the same agent running on this machine.
- The training image. Its packages resolve for Linux, but it hasn't been built.

## Not built yet

- Preference optimization.
- Llama and Gemma: listed, but a person must first accept their licenses. Mistral 7B and DeepSeek need more memory than a 16 GB machine.
- Automatic approval of free-text models: word overlap can't show that an answer is right.
- Pictures, sound and files through the gateway: they can't be redacted.
- More software connections for the assistant.
- Encrypting the working copy on disk.

## Tests

```bash
python -m pytest tests/test_model_engine.py tests/test_model_platform.py tests/test_model_studio.py -q
```

The ones that train are skipped without `venv-ml`. The Postgres tests run where Postgres is installed, or with `PG_BIN` set to its `bin` folder.
