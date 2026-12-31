import argparse

import uvicorn

if __name__ == "__main__":
    options = argparse.ArgumentParser()
    options.add_argument("--port", type=int, default=8000)
    options.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to open it from phones on the same Wi-Fi")
    args = options.parse_args()
    print(f"Rider http://localhost:{args.port}/   Driver /driver   Control /control")
    # One worker only: the live state is in memory.
    uvicorn.run("masar.main:app", host=args.host, port=args.port, log_level="warning")
