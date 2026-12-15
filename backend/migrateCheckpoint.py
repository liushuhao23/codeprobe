from asyncio import run

from app.storage.checkpoint import initializeCheckpoint

if __name__ == "__main__":
    run(initializeCheckpoint())
