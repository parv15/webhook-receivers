import uvicorn

from .config import load_config


def main() -> None:
    uvicorn.run("receiver.main:app", port=load_config().port)


if __name__ == "__main__":
    main()
