import re
from dataclasses import dataclass

from . import versions
from .keyless import BETA_IDENTITY, IDENTITY, ISSUER


@dataclass(frozen=True, slots=True)
class RequiredClaims:
    channel: str
    tag: str
    commit: str
    issuer: str
    repository: str
    identity: str
    ref: str
    trigger: str


class InvalidCandidate(ValueError):
    """The candidate cannot be bound to the selected desktop channel."""


def required_claims(channel: str, tag: str, commit: str) -> RequiredClaims:
    """Return expectations for a locally selected channel, not proof of verification."""
    if not all(type(value) is str for value in (channel, tag, commit)):
        raise InvalidCandidate('Expected string inputs')
    if channel not in ('stable', 'beta'):
        raise InvalidCandidate('Unknown desktop channel')
    try:
        versions.order(tag)
    except ValueError as exc:
        raise InvalidCandidate('Invalid release tag') from exc
    beta = channel == 'beta'
    if beta != ('-beta.' in tag):
        raise InvalidCandidate('Tag does not match desktop channel')
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise InvalidCandidate('Expected a full lowercase commit SHA')
    return RequiredClaims(
        channel=channel, tag=tag, commit=commit, issuer=ISSUER,
        repository='blackbxdev/ai-usage-tracker',
        identity=BETA_IDENTITY if beta else IDENTITY,
        ref='refs/heads/develop' if beta else 'refs/heads/main',
        trigger='push' if beta else 'workflow_dispatch',
    )
