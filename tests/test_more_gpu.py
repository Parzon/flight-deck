import pytest

from flight_deck.gpu import (
    CARD_COMMAND,
    HOLDERS_COMMAND,
    TIMEOUT_SECONDS,
    Holder,
    parse_card,
    parse_holders,
    read_gpu,
    read_mode,
)
from flight_deck.outside import CommandResult
from flight_deck.reading import SourceError


def test_only_the_first_card_counts():
    gpu = parse_card(
        "\n\nCard A, 1, 2, 3, 4, 5.5, 6\nCard B, 10, 20, 30, 40, 50, 60\n", (Holder("x", 1),), "media"
    )
    assert (gpu.name, gpu.memory_used_mib, gpu.mode, gpu.holders) == ("Card A", 1, "media", (Holder("x", 1),))


def test_whole_numbers_with_decimals_are_rounded():
    gpu = parse_card("Card, 10.6, 100.0, 7.4, 85.9, 1, 2", (), "code")
    assert (gpu.memory_used_mib, gpu.memory_total_mib, gpu.utilization_percent, gpu.temperature_c) == (
        11,
        100,
        7,
        86,
    )
    assert isinstance(gpu.temperature_c, int)


def test_zero_is_a_number_and_not_a_missing_one():
    gpu = parse_card("Card, 0, 100, 0, 0, 0.00, 0", (), "code")
    assert (gpu.memory_used_mib, gpu.utilization_percent, gpu.temperature_c, gpu.power_watts) == (
        0,
        0,
        0,
        0.0,
    )


@pytest.mark.parametrize(
    "line",
    [
        "Card, 1, 2, 3, 4, 5",
        "Card, 1, 2, 3, 4, 5, 6, 7",
        "Card, 1, [N/A], 3, 4, 5, 6",
        "Card, nan, 2, 3, 4, 5, 6",
    ],
)
def test_the_error_contains_the_line(line):
    with pytest.raises(SourceError) as caught:
        parse_card(line, (), "code")
    assert line in str(caught.value)


def test_equal_amounts_are_sorted_by_name_and_equal_names_stay_apart():
    text = "1, /b/python, 100\n2, /a/python, 100\n3, /usr/bin/blender, 100\n4, /c/python, 900\n"
    assert parse_holders(text) == (
        Holder("python", 900),
        Holder("blender", 100),
        Holder("python", 100),
        Holder("python", 100),
    )


def test_holders_without_a_memory_number_or_a_path():
    text = "\n1, /bin/ghost, [N/A]\n2, [Not Found], 30\n3, worker, 20\ngarbage\n"
    assert parse_holders(text) == (Holder("[Not Found]", 30), Holder("worker", 20))


def test_a_path_with_spaces_and_commas():
    assert parse_holders("9, /opt/My App, v2/run it, 44") == (Holder("run it", 44),)


@pytest.mark.parametrize(
    ("content", "mode"),
    [
        ("media", "media"),
        ("  media \n", "media"),
        ("MEDIA", "code"),
        ("", "code"),
        ("code\n", "code"),
        ("multimedia", "code"),
    ],
)
def test_what_the_mode_file_may_say(tmp_path, content, mode):
    (tmp_path / "mode").write_text(content)
    assert read_mode(tmp_path / "mode") == mode


def test_bytes_that_are_not_text_and_a_folder_mean_code(tmp_path):
    (tmp_path / "mode").write_bytes(b"\xff\xfe\x00")
    assert read_mode(tmp_path / "mode") == "code"
    assert read_mode(tmp_path) == "code"


def test_both_commands_run_with_the_time_limit(tmp_path):
    calls = []

    def run(arguments, timeout_seconds):
        calls.append((tuple(arguments), timeout_seconds))
        return CommandResult(0, "Card, 1, 2, 3, 4, 5, 6" if tuple(arguments) == tuple(CARD_COMMAND) else "")

    assert read_gpu(run, tmp_path / "mode").holders == ()
    assert sorted(calls) == sorted(
        [(tuple(CARD_COMMAND), TIMEOUT_SECONDS), (tuple(HOLDERS_COMMAND), TIMEOUT_SECONDS)]
    )


@pytest.mark.parametrize(
    ("out", "err", "message"),
    [
        ("from out\n", " \nfrom err\nsecond\n", "nvidia-smi failed: from err"),
        ("  from out  \n", "\n", "nvidia-smi failed: from out"),
        ("", "", "nvidia-smi failed: exit code 6"),
    ],
)
def test_the_reason_of_a_failure_in_the_second_command(tmp_path, out, err, message):
    def run(arguments, timeout_seconds):
        if tuple(arguments) == tuple(CARD_COMMAND):
            return CommandResult(0, "Card, 1, 2, 3, 4, 5, 6")
        return CommandResult(6, out, err)

    with pytest.raises(SourceError) as caught:
        read_gpu(run, tmp_path / "mode")
    assert " ".join(str(caught.value).split()) == message  # white space around the line may stay


def test_an_error_of_run_is_passed_on(tmp_path):
    def run(arguments, timeout_seconds):
        raise SourceError("nvidia-smi timed out after 1 s")

    with pytest.raises(SourceError, match="^nvidia-smi timed out after 1 s$"):
        read_gpu(run, tmp_path / "mode")
