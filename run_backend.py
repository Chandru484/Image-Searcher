import os
import sys
from dotenv import load_dotenv

load_dotenv()

# Absolute path to backend directory
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "backend"))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

if __name__ == "__main__":
    import uvicorn

    # Support optional port argument: python run_backend.py 8001
    port = 8001
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    else:
        port = int(os.getenv("PORT", "8001"))

    print("=" * 60)
    print("  StoreImage Finder Backend Server")
    print(f"  API running on: http://127.0.0.1:{port}")
    print(f"  Swagger Docs on: http://127.0.0.1:{port}/docs")
    print(f"  Health Check on: http://127.0.0.1:{port}/health")
    print("=" * 60)

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=port,
        reload=True,
        app_dir=backend_dir,
    )
