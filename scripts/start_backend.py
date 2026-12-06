import os

import uvicorn


def main():
    from services.backend.migrate import migrate
    from services.backend.storage import make_engine

    engine = make_engine()
    try:
        migrate(engine, "head")
    finally:
        engine.dispose()

    if os.getenv("SEED_SYNTHETIC") == "1":
        from scripts.demo import seed

        seed()
    uvicorn.run(
        "services.backend.app:create_app", factory=True, host="0.0.0.0", port=8000, access_log=False
    )


if __name__ == "__main__":
    main()
