# SPDX-License-Identifier: AGPL-3.0-or-later
"""J.O.B.S. — Job Opportunity Builder System: local core.

Milestone 0 (spike) contents:
  paths.py  where the app keeps its data on each OS
  vault.py  the data key and the "slots" that unlock it (password, recovery key, security key)
  db.py     the SQLCipher-encrypted database
  fido.py   security keys / Windows Hello, done here in Python instead of in the window
  app.py    the local HTTP API and the web UI
"""

__version__ = "0.1.2"
