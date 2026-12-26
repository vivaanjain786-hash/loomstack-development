import argparse

from app import create_app
from app.extensions import get_engine
from integrations.mill_notification_worker import run_worker

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        engine = get_engine(app)
        run_worker(app, engine, once=args.once)
