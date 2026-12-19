import os
import re
from importlib import import_module


class CredentialError(RuntimeError):
    pass


def _validated(value: str | None) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,1024}', value):
        raise CredentialError('Enter a single OpenRouter API key without spaces or line breaks.')
    return value


def _keyring(*, store: str | None = None) -> str | None:
    try:
        import gi
        gi.require_version('Secret', '1')
        Secret = import_module('gi.repository.Secret')
    except (ImportError, ValueError, OSError):
        raise CredentialError('Keyring support requires libsecret and its Python GI bindings.') from None

    try:
        schema = Secret.Schema.new('dev.blackbx.AIUsageTracker.OpenRouter', Secret.SchemaFlags.NONE,
                                   {'provider': Secret.SchemaAttributeType.STRING})
        attributes = {'provider': 'openrouter'}
        service = Secret.Service.get_sync(Secret.ServiceFlags.OPEN_SESSION, None)
        if store is None:
            item = service.lookup_sync(schema, attributes, None)
            return None if item is None else item.get_text()
        item = Secret.Value.new(store, -1, 'text/plain')
        if service.store_sync(schema, attributes, None, 'AI Usage Tracker OpenRouter API key', item, None):
            return None
    except Exception:
        # Raise outside this handler so a backend error cannot carry the key in its context.
        failure = 'Cannot access the desktop keyring. Check that Secret Service is available and unlocked.'
    else:
        failure = 'The desktop keyring did not save the OpenRouter key. Unlock it and try again.'
    raise CredentialError(failure)


def get_key(source: str) -> str:
    match source:
        case 'environment':
            value = os.environ.get('OPENROUTER_API_KEY')
            if not value:
                raise CredentialError('Set OPENROUTER_API_KEY in the environment used to start AI Usage Tracker.')
        case 'keyring':
            value = _keyring()
            if not value:
                raise CredentialError('No OpenRouter key found. Save a key in AI Usage Tracker settings.')
        case _:
            raise CredentialError('Choose Environment or Keyring for the OpenRouter key.')
    return _validated(value)


def save_key(value: str) -> None:
    _keyring(store=_validated(value))
