# Model evaluation sandbox

Replays past /ask questions through several models, has the answers graded blind, and reports quality, speed and cost. It is offline tooling. Nothing in the bot imports it, no job runs it, and it holds no Discord, Dropbox or Railway access.

**What is where.** This folder is code and is public. The questions, the alias map, results, spend records and reports hold member conversations and bank research. They live in the private repository (`model-eval/`) and never here. The command refuses a data folder inside this repository.

## A run

```
python -m model_eval check    --data <folder>                         # evidence, keys, money spent
python -m model_eval estimate --data <folder> --stage full
python -m model_eval run      --data <folder> --stage calibration      # rehearsal: fake models, no cost
python -m model_eval approve  --data <folder> --stage calibration --live --by <name> --reference <link>
python -m model_eval run      --data <folder> --stage calibration --live
python -m model_eval judge    --data <folder> --stage calibration --live
python -m model_eval report   --data <folder> --stage calibration --live
```

Then the same with `--stage full`, which cannot be approved until the calibration has run. A stopped run continues where it was. `--questions q08,q11` runs a few chosen questions inside the stage's limit. `--stage style` is for a quiz of the owner's own taste: it has its own limit and approval, and always needs `--questions`. `judge` and `report` cover the questions named, so name the earlier ones too to keep them in. `judge` writes one packet a question and pass. A Claude session reads each packet's `BRIEF.md`, `turn.json` and charts and writes its verdict to `raw/<packet>.json`, and running `judge` again checks and stores them. `--judge-by cli` uses `claude -p` where that is signed in.

## The two tests

- `--mode evidence`: every model gets the same instructions, conversation and lookup results. The only tool is `run_python`, and only on a question that wants a chart or a calculation.
- `--mode tools`: every model gets production's tool declarations and chooses. A call is answered from what production looked up that day. Any other lookup returns "not recorded", which the report counts and the grade does not punish.

## Money

`settings.HARD_CEILING_USD` is the most this package can ever spend, across all runs together. Each attempt first reserves its worst case (all input at the full price, the whole output allowance). A reservation that would pass the ceiling or the stage's limit is refused before the call, so a run can end short and cannot end over. A call whose cost is unknown stays charged at its worst case. A live call also needs the owner's recorded approval for that stage. Put a provider-side limit on each key as well.

Keys: `EVAL_GEMINI_API_KEY` (a separate Google project, never the bot's key), `EVAL_XAI_API_KEY`, `EVAL_OPENAI_API_KEY`.

## Adding a model

Add a `Config` to `settings.CONFIGS` with the price from the provider's own page and the key's variable name, and add it to `PRIORITY`. A new provider also needs a session class in `providers.py`.

To test instructions and not a model, give the `Config` a `guide`: the name of a `*-guide.md` page in the data folder, added after the bot's own instructions. `flash_lite_styled` is production's Flash-Lite with `style-guide.md`, `flash_lite_jokes` the same with `jokes-guide.md` on the turns the bot itself classed as banter (`guide_kind`). These run only when named in `--models`.

## How this differs from the live bot

- The models' own text is graded. Production then runs about 40 checks that add code-built lines, cut sentences or replace the answer. Lines code posted that day are shown to the grader separately.
- `run_python` stands in for Gemini's built-in code execution, and recorded passages stand in for Google Search, so every provider has the same tools.
- The rule that shields protected members from roasts is added per member in production and is not in these questions.
- Images in the chat are given as their stored text.
- One instruction text, written for Flash-Lite, is used for all models. A challenger may do better with its own.
- The grader is Claude. It is not one of the models compared, and it is still one model's taste.
