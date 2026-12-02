"""One-time: copy the place catalog from your SideQuest-ML clone into the Railway Postgres table places_catalog.

    DATABASE_URL=postgresql://... python scripts/load_catalog.py [path/to/places_catalog.parquet]

Use the database's *public* URL (Railway > Postgres > Connect). Re-running replaces the table.
"""
import os
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT.parent / "SideQuest-ML" / "models" / "places_kmeans_v1" / "output" / "app" / "data" / "places_catalog.parquet"

path = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SIDEQUEST_CATALOG", DEFAULT)).expanduser()
url = os.environ["DATABASE_URL"].replace("postgres://", "postgresql+psycopg://", 1).replace("postgresql://", "postgresql+psycopg://", 1)

df = pd.read_parquet(path)
df.to_sql("places_catalog", create_engine(url), if_exists="replace", index=False, chunksize=1000, method="multi")
print(f"Loaded {len(df):,} rows from {path} into places_catalog.")
