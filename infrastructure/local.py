"""Independent local processes, no Docker daemon required."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("search", "profile", "inventory", "pricing", "metrics", "config", "logs", "quality", "index", "job", "storage", "metrics_archive", "logs_archive", "pricing_cache")


def main():
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    processes = []
    env = dict(os.environ)
    env.setdefault("SERVICE_DATABASE_URL", env.get("DATABASE_URL", "sqlite:///executions.db"))
    try:
        subprocess.run([sys.executable, "-m", "infrastructure.migrate"], cwd=ROOT, env=env, check=True)
        for port, name in enumerate(NAMES, 8111):
            env[f"{name.upper()}_URL"] = f"http://127.0.0.1:{port}"
            processes.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "services.app:app", "--host", "127.0.0.1", "--port", str(port)],
                             cwd=ROOT, env={**env, "SERVICE_NAME": name}))
        processes.append(subprocess.Popen([sys.executable, "-m", "agent.runtime.worker"], cwd=ROOT, env=env))
        processes.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "gateway.app:app", "--host", "0.0.0.0", "--port", "3000"], cwd=ROOT, env=env))
        while all(p.poll() is None for p in processes):
            time.sleep(.5)
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
