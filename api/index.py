import os
import sys

# serve.py lives in model/ — put it on the path so its relative artifact
# loads (model/artifacts/*) keep working unchanged.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "model"))

from fastapi import FastAPI

from serve import app as model_app

# Vercel rewrites /api/* to this function with the original URL intact,
# so the model API is mounted under /api (e.g. POST /api/predict).
app = FastAPI()
app.mount("/api", model_app)
