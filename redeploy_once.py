import asyncio
from dotenv import load_dotenv

load_dotenv()

from orchestrator import resume_pipeline


async def _notify(msg: str):
    # Console-friendly notify for one-off resume runs
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode("ascii", "ignore").decode("ascii", "ignore"))


def main():
    load_dotenv()
    session_id = "7921443132_03190954"
    asyncio.run(resume_pipeline(session_id, _notify))


if __name__ == "__main__":
    main()
