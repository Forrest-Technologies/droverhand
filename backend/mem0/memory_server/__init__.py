"""The memory service DroverHand runs beside itself: Mem0's extraction and search (docs/adr/0072).

Mem0 is used as a library. Its own server, store and history are not: this package keeps every text
in two PostgreSQL tables, so forgetting a conversation is one transaction that leaves nothing.
"""
