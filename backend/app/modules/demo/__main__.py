# The demo command (Story 8.2): python -m app.modules.demo reset
# Deletes the demo Businesses (if any) and seeds them again, in ONE transaction: on any error,
# nothing changes. deploy.sh runs it after each demo deploy (AR-20).
import sys

from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.business import service as business_service
from app.modules.demo.reset import reset_demo


def main(argv: list[str]) -> int:
    if argv != ["reset"]:
        print("usage: python -m app.modules.demo reset", file=sys.stderr)
        return 2
    with Session(get_engine()) as session, session.begin():  # begin(): commit at the end
        made = reset_demo(session)
        links = []
        for key, seeded in made.items():
            with tenant_scope(seeded.business_id):
                links.append(f"{key}: /c/{business_service.inbox_facts(session).chat_slug}")
    print(f"seeded {len(made)} demo Businesses")
    print("\n".join(links))  # the chat link is new on every reset
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
