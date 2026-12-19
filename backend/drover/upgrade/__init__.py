"""The one-time upgrade of a .NET server's data to this server (docs/python-backend/upgrade.md).

``backup.sh`` (PostgreSQL image) takes and verifies the backup; ``python -m drover.upgrade``
converts the stored secrets and the Web Push key; ``state`` is what the serving processes check
before they serve.
"""
