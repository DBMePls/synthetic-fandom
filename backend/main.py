from fastapi import FastAPI

app = FastAPI(title="Fandom Sim")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
