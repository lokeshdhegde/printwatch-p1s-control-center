"""Local encrypted credentials. macOS keeps the encryption key in Keychain."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class CredentialStore:
    def __init__(self, directory: Path, keyring_backend=None):
        self.directory=Path(directory)
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.path=self.directory/'credentials.enc'
        self.lock=threading.RLock()
        self.warning=None
        self.backend='private file'
        identifier=hashlib.sha256(str(self.directory.resolve()).encode()).hexdigest()[:24]
        key=None
        path=self.directory/'credentials.key'
        # Keep the same key after a previous Keychain fallback; never rotate it silently.
        if path.exists():
            key=path.read_bytes()
            path.chmod(0o600)
        if key is None and (keyring_backend is not None or (sys.platform=='darwin' and os.environ.get('PRINTWATCH_CREDENTIAL_BACKEND')!='file')):
            try:
                if keyring_backend is None:
                    import keyring
                    keyring_backend=keyring.get_keyring()
                value=keyring_backend.get_password('Printwatch Local',identifier)
                if not value:
                    if self.path.exists():
                        raise RuntimeError('The existing vault encryption key is unavailable.')
                    value=Fernet.generate_key().decode()
                    keyring_backend.set_password('Printwatch Local',identifier,value)
                key=value.encode()
                self.backend='macOS Keychain'
            except Exception:
                self.warning='Keychain unavailable. Credentials use a private local key file instead.'
        if key is None:
            if self.path.exists() and not path.exists():
                # A sandbox/locked Keychain must never create a new file key
                # that shadows the real Keychain key for an existing vault.
                self.backend='unavailable'
                self.warning='Saved credentials require their existing encryption key. Unlock/allow this app’s Keychain access and restart. The saved vault has not been replaced.'
                self.cipher=None
                return
            if path.exists():key=path.read_bytes()
            else:
                key=Fernet.generate_key()
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'wb') as file:file.write(key)
            path.chmod(0o600)
        self.cipher=Fernet(key)

    def load(self):
        with self.lock:
            if not self.path.exists():return {}
            if self.cipher is None:return {}
            try:
                value=json.loads(self.cipher.decrypt(self.path.read_bytes()))
                return value if isinstance(value,dict) else {}
            except (InvalidToken,ValueError,OSError):
                self.warning='Saved credentials could not be opened. Sign in again to replace them.'
                return {}

    def save(self,value):
        with self.lock:
            if self.cipher is None:
                raise RuntimeError('Cannot save credentials while the existing vault encryption key is unavailable. Restore Keychain access first; saved credentials were not changed.')
            raw=self.cipher.encrypt(json.dumps(value).encode())
            temporary=self.path.with_suffix('.tmp')
            fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
            with os.fdopen(fd,'wb') as file:file.write(raw)
            temporary.replace(self.path)
            self.path.chmod(0o600)

    def clear(self):
        with self.lock:self.path.unlink(missing_ok=True)
