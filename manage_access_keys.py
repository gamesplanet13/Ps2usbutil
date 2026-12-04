"""Owner-only access key management. Run on the machine with the customer billing database."""
import argparse
import json
import os
from datetime import datetime
from pathlib import Path

from billing import Billing, IST, PLANS

BASE = Path(__file__).resolve().parent


def label(plan):
    return "1 hour" if plan == "trial" else PLANS[plan][0]


def list_keys(billing):
    keys = billing.list_access_keys()
    if not keys:
        print("No access keys yet.")
    for key in keys:
        state = "Redeemed" if key["redeemed_at"] else "Revoked" if key["revoked_at"] else "Ready"
        created = datetime.fromtimestamp(key["created"], IST).strftime("%Y-%m-%d %H:%M IST")
        print(f'{key["id"]}  {label(key["plan"]):10}  {state:8}  {created}')


def create_key(billing, plan):
    key_id, code = billing.issue_access_key(plan)
    print(f"Duration: {label(plan)}\nKey reference: {key_id}\nCustomer access key: {code}")
    print("Copy the customer access key now. This is the only time it is shown.")


def activate_starter(billing):
    manifest = billing.path.parent / "starter_access_key.json"
    if not manifest.is_file():
        manifest = BASE / "starter_access_key.json"
    if not manifest.is_file():
        raise ValueError("Copy starter_access_key.json from your owner ZIP into the customer data directory, or generate a new key.")
    starter = json.loads(manifest.read_text(encoding="utf-8"))
    key_id, inserted = billing.register_access_key(starter["digest"], starter["plan"])
    if inserted:
        print(f"Starter key is ready. Reference: {key_id}. Give the customer the code in the owner key file.")
    else:
        print(f"Starter key was already registered. Reference: {key_id}. Use List keys to check its status.")


def revoke_key(billing, key_id):
    if not billing.revoke_access_key(key_id.strip().lower()):
        raise ValueError("This key reference is unknown, already used, or already revoked")
    print("Unused access key revoked.")


def menu(billing):
    plans = list(PLANS)
    while True:
        print("\nGamesPlanet PS2 USB · Owner access keys")
        print("1. Generate a new key\n2. Activate the starter key\n3. List keys\n4. Revoke an unused key\n5. Exit")
        option = input("Choose: ").strip()
        try:
            if option == "1":
                for index, plan in enumerate(plans, 1):
                    print(f"{index}. {label(plan)}")
                selection = input("Select duration: ").strip()
                if selection not in {str(i) for i in range(1, len(plans) + 1)}:
                    raise ValueError("Choose a listed duration")
                create_key(billing, plans[int(selection) - 1])
            elif option == "2":
                activate_starter(billing)
            elif option == "3":
                list_keys(billing)
            elif option == "4":
                revoke_key(billing, input("Key reference: "))
            elif option == "5":
                return
        except (OSError, ValueError, RuntimeError) as error:
            print(error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("GP_DATA", BASE / "data")))
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("list")
    actions.add_parser("activate-starter")
    actions.add_parser("issue").add_argument("plan", choices=PLANS)
    actions.add_parser("revoke").add_argument("key_id")
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    print(f"Customer database: {args.data_dir.resolve() / 'billing.sqlite3'}")
    billing = Billing(args.data_dir / "billing.sqlite3", "", "")
    try:
        if args.action == "list":
            list_keys(billing)
        elif args.action == "issue":
            create_key(billing, args.plan)
        elif args.action == "activate-starter":
            activate_starter(billing)
        elif args.action == "revoke":
            revoke_key(billing, args.key_id)
        else:
            menu(billing)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, str(error) + "\n")
    except (KeyboardInterrupt, EOFError):
        print()


if __name__ == "__main__":
    main()
