import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "model"))

from fastapi import FastAPI

from serve import app as model_app

app = FastAPI()
app.mount("/api", model_app)
