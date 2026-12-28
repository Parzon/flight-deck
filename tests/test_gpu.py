import pytest

from flight_deck.gpu import (
    CARD_COMMAND,
    HOLDERS_COMMAND,
    Holder,
    parse_card,
    parse_holders,
    read_gpu,
    read_mode,
)
from flight_deck.outside import CommandResult
from flight_deck.reading import SourceError

CARD = "NVIDIA RTX 6000 Ada Generation, 40376, 49140, 100, 86, 298.54, 300.00\n"
HOLDERS = "137674, /home/owner/llama/llama-server, 12346\n179816, /srv/train/.venv/bin/python, 27904\n"


def answers(card=CARD, holders=HOLDERS, code=0, err=""):
    def run(arguments, timeout_seconds):
        assert 0 < timeout_seconds <= 2
        return CommandResult(
            code, {tuple(CARD_COMMAND): card, tuple(HOLDERS_COMMAND): holders}[tuple(arguments)], err
        )

    return run


def test_the_numbers_of_the_card():
    gpu = parse_card(CARD, (), "code")
    assert gpu.name == "NVIDIA RTX 6000 Ada Generation"
    assert (gpu.memory_used_mib, gpu.memory_total_mib) == (40376, 49140)
    assert (gpu.utilization_percent, gpu.temperature_c) == (100, 86)
    assert (gpu.power_watts, gpu.power_limit_watts) == (298.54, 300.0)


def test_a_number_the_card_does_not_know_is_none():
    gpu = parse_card("Small Card, 10, 100, [N/A], 40, [Not Supported], [N/A]", (), "code")
    assert (gpu.utilization_percent, gpu.power_watts, gpu.power_limit_watts) == (None, None, None)
    assert gpu.temperature_c == 40


@pytest.mark.parametrize("text", ["", "\n", "No devices were found", "Card, [N/A], 100, 1, 1, 1, 1"])
def test_output_without_the_memory_numbers_is_an_error(text):
    with pytest.raises(SourceError):
        parse_card(text, (), "code")


def test_holders_are_named_by_program_and_sorted_by_memory():
    assert parse_holders(HOLDERS) == (Holder("python", 27904), Holder("llama-server", 12346))
    assert parse_holders("") == ()


def test_a_program_path_can_contain_commas():
    assert parse_holders("7, /srv/a, b/render, final, 512") == (Holder("render, final", 512),)


def test_the_mode_is_code_unless_the_file_says_media(tmp_path):
    file = tmp_path / "gpu-mode"
    assert read_mode(file) == "code"
    file.write_text("media\n")
    assert read_mode(file) == "media"


def test_everything_together(tmp_path):
    gpu = read_gpu(answers(), tmp_path / "gpu-mode")
    assert gpu.mode == "code"
    assert [holder.name for holder in gpu.holders] == ["python", "llama-server"]


def test_a_failed_command_gives_its_first_line(tmp_path):
    text = "\nNVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.\nMore.\n"
    with pytest.raises(SourceError) as caught:
        read_gpu(answers(card=text, holders=text, code=9), tmp_path / "gpu-mode")
    assert str(caught.value) == (
        "nvidia-smi failed: NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver."
    )
