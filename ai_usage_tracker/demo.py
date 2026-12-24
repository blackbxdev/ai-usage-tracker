from .config import Config, default_config
from .contracts import MenuLine, Settings, Snapshot, StripValue
from .providers.codex import CodexDisplay, credit_lines


def demo_config() -> Config:
    data = default_config()
    data['providers']['openrouter']['enabled'] = True
    data['providers']['codex']['enabled'] = True
    data['notifications']['enabled'] = False
    return data


class SampleOpenRouter:
    provider_id = 'openrouter'
    placeholder = StripValue('$--.--', 'Waiting for sample balance')

    def poll(self, settings: Settings) -> Snapshot:
        text = f"${42.75:.{settings['decimals']}f}"
        return Snapshot(StripValue(text, 'OpenRouter balance'), (MenuLine('Spend rate: $0.25/min'),))


class SampleCodex:
    provider_id = 'codex'
    placeholder = StripValue('--%', 'Waiting for sample allowance')

    def poll(self, settings: Settings) -> Snapshot:
        metric = settings['metric']
        remaining = 74 if metric == 'weekly' else 38
        text = f"{remaining:.{settings['decimals']}f}%"
        lines = tuple(credit_lines('13', 2)) if settings['show_credits'] else ()
        return CodexDisplay(StripValue(text, f'Codex {metric} allowance remaining'), lines,
                            balance='13', banked_resets=2)
