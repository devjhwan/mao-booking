import os
import sys

import uvicorn

from booking.app import create_app


def main() -> int:
    token = os.environ.get("BOOKING_ADMIN_TOKEN", "")
    if not token:
        print("BOOKING_ADMIN_TOKEN must be set", file=sys.stderr)
        return 1
    port = int(os.environ.get("BOOKING_PORT", "8000"))
    app = create_app(
        db_path=os.environ.get("BOOKING_DB_PATH", "data/booking.db"),
        admin_token=token,
        test_mode=os.environ.get("BOOKING_TEST_CLOCK") == "1",
        demo_mode=os.environ.get("BOOKING_DEMO") == "1",
    )
    uvicorn.run(app, host="127.0.0.1", port=port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
