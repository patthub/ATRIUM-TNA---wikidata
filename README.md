# ELB × Wikidata – ATRIUM TNA proof of concept

Measure and improve how European Literary Bibliography (ELB) entities are linked to Wikidata, on a demo sample.

```bash
pip install -r requirements.txt
python scripts/harvest_elb.py          # 2000 PBL records -> data/elb_entities.csv
jupyter lab notebooks/                 # 01 baseline -> 02 matching -> 03 edge cases -> 01 again -> 04 before/after
```

Notebooks also run on Google Colab (data in `MyDrive/ELB_Wikidata/`). Nothing here writes to Wikidata:
outputs are CSV files and QuickStatements for human review. Details: `CLAUDE.md`.
