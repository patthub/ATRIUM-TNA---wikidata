# ELB × Wikidata – ATRIUM TNA proof of concept

Measure and improve how European Literary Bibliography (ELB) entities are linked to Wikidata, on a demo sample.

```bash
pip install -r requirements.txt
python scripts/harvest_elb.py          # 2000 PBL records -> data/elb_entities.csv
jupyter lab notebooks/                 # 01 baseline -> 02 matching -> 03 edge cases -> 01 again -> 04 before/after
```

Notebooks also run on Google Colab (data in `MyDrive/ELB_Wikidata/`). Nothing here writes to Wikidata:
outputs are CSV files and QuickStatements for human review. Details: `CLAUDE.md`.

## LLM (optional)

`backend/llm.py` gives the application access to a language model chosen by the operator, independent of the ELB
work: local servers (Ollama, LM Studio, llama.cpp, vLLM), Hugging Face Inference Providers, OpenAI-compatible
commercial services (OpenAI, Mistral, OpenRouter, Gemini) and Anthropic (official SDK, `pip install anthropic`).

```bash
cp config/llm.example.toml config/llm.toml     # or set LLM_PROVIDER, LLM_MODEL, ... in the environment
python backend/llm.py providers                # presets
python backend/llm.py check                    # one test request
```

API keys are read from the environment variable named in the configuration; `config/llm.toml` and `.env` are
git-ignored.
