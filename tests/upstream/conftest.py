"""research-sources' channel tests, run against this plugin's reader process (socialreader.entry).

The test files next to this one are byte-for-byte copies from research-sources at 9faa9c4
(Copyright (c) 2026 Samuel Zhang, MIT); tests/test_vendor.py checks that. They import `rsrc.cli`, which
this plugin does not ship: `rsrc.cli` here is socialreader.entry, which keeps its `main(argv, ctx)` and
`Context`. Tests of actions this plugin does not register are deselected below, each with its reason.
The fixtures are research-sources' conftest.py fixtures these files use.
"""

import json
import os

import pytest

import rsrc
from socialreader import entry

rsrc.cli = entry  # `from rsrc import cli` in the copied files

# Tests this plugin deselects: file -> (reason, test names). The names are exact (no prefixes), so a
# test added by a later sync runs until someone decides about it here.
YOUTUBE_READ_TESTS = (
    "test_read_is_a_metadata_run_then_a_run_for_the_chosen_track",
    "test_read_keeps_repeated_speech_after_a_caption_gap",
    "test_read_of_a_dubbed_video_asks_only_for_its_own_speech_recognition_track",
    "test_read_never_forces_a_player_client_a_cookie_a_proxy_or_a_translated_track",
    "test_read_keeps_its_caption_file_in_a_directory_that_is_gone_afterwards",
    "test_read_gets_only_the_chosen_vtt_from_the_first_extraction",
    "test_failed_direct_caption_get_returns_an_error_without_a_retry",
    "test_a_refused_or_broken_direct_caption_get_falls_back_to_one_caption_run",
    "test_read_envelope_names_the_channel_action_and_input",
    "test_read_item_maps_the_recorded_video",
    "test_read_text_is_the_uploaded_transcript",
    "test_read_text_is_the_automatic_transcript_of_the_original_audio",
    "test_read_raw_is_the_named_record",
    "test_read_raw_lists_the_caption_tracks_without_the_translations",
    "test_read_record_has_null_for_a_field_yt_dlp_did_not_report",
    "test_read_published_at_is_the_timestamp_else_the_upload_date",
    "test_read_engagement_holds_only_the_integer_counts",
    "test_read_words_cuts_the_transcript_and_says_so",
    "test_read_words_equal_to_the_transcript_length_cuts_nothing",
    "test_read_output_holds_no_caption_or_stream_address",
    "test_a_video_with_no_caption_track_gets_an_audio_run_then_vidscribe",
    "test_a_recognised_transcript_is_the_text_and_says_how_it_was_made",
    "test_a_recognition_that_was_cut_off_is_partial",
    "test_a_recognised_transcript_is_cut_to_words_too",
    "test_recognition_runs_within_the_limits",
    "test_recognition_limits_refuse_before_the_audio_run",
    "test_without_vidscribe_on_path_there_is_no_audio_run",
    "test_an_audio_file_that_is_missing_empty_or_too_large_is_not_recognised",
    "test_an_audio_file_of_exactly_the_limit_is_recognised",
    "test_vidscribe_failing_is_a_missing_transcript_not_a_failed_read",
    "test_vidscribe_writing_no_words_is_an_empty_transcript",
    "test_a_video_with_captions_is_never_recognised",
    "test_a_video_whose_only_captions_are_in_another_language_is_never_recognised",
    "test_read_accepts_an_id_or_a_video_url_and_reads_the_same_video",
    "test_read_of_anything_else_is_usage_with_no_run",
    "test_read_words_outside_1_to_40000_is_usage_with_no_run",
    "test_read_words_at_either_end_of_the_range_is_accepted",
    "test_read_without_a_needed_program_is_config_naming_it_with_no_run",
    "test_read_looks_for_its_programs_only_on_the_path_it_was_given",
    "test_a_wrong_argument_is_reported_before_a_missing_program",
    "test_a_track_choice_that_gives_no_track_returns_the_details_and_makes_no_other_run",
    "test_a_warning_on_the_metadata_run_means_no_caption_request",
    "test_the_note_holds_the_first_200_characters_of_the_warning",
    "test_a_warning_on_the_metadata_run_means_no_speech_recognition_either",
    "test_a_caption_run_that_leaves_no_file_is_caption_fetch_empty",
    "test_a_caption_file_over_4_mib_is_caption_fetch_empty",
    "test_a_caption_file_of_exactly_4_mib_is_read",
    "test_a_caption_file_that_cannot_be_read_is_caption_fetch_empty",
    "test_a_caption_file_with_no_spoken_text_is_transcript_empty",
    "test_a_failed_metadata_run_returns_no_item_and_makes_no_other_run",
    "test_an_age_restricted_video_is_explained_not_called_a_block",
    "test_metadata_past_the_32_mib_limit_says_so",
    "test_metadata_for_another_video_is_url_mismatch",
    "test_metadata_without_a_video_id_is_url_mismatch_and_rejects_no_address",
    "test_a_failed_caption_run_keeps_the_item_and_sets_the_error",
    "test_a_failed_audio_run_keeps_the_item_and_is_never_followed_by_recognition",
    "test_an_error_message_never_holds_an_address_from_stderr",
    "test_an_address_longer_than_the_kept_tail_is_removed_whole",
    "test_a_warning_note_never_holds_an_address",
    "test_a_stream_host_or_caller_address_without_a_scheme_is_removed_too",
    "test_a_warning_note_drops_a_stream_host_without_a_scheme_too",
    "test_each_run_gets_its_own_limit_while_the_100_s_last",
    "test_a_run_gets_only_what_is_left_of_the_100_s",
    "test_with_nothing_left_the_caption_run_is_not_started",
    "test_with_nothing_left_the_audio_run_is_not_started",
    "test_with_nothing_left_vidscribe_is_not_started",
    "test_a_caption_address_that_cannot_be_parsed_is_never_chosen",
    "test_an_unparseable_address_on_another_track_does_not_lose_the_read",
    "test_the_temporary_directory_is_gone_after_a_failure_too",
    "test_unknown_media_codec_keeps_captions_but_never_masks_a_second_warning",
    "test_read_hint_accepts_ids_starting_with_a_dash",
)

DESELECTED = {
    "test_youtube.py": ("youtube read (video details and transcript) is not an action of this plugin",
                        YOUTUBE_READ_TESTS),
    "test_x_fx.py": ("the User-Agent names this plugin, not research-sources (VENDORED.md); "
                     "tests/test_entry.py checks it", ("test_requests_name_rsrc_in_the_user_agent",)),
}


def pytest_collection_modifyitems(config, items):
    kept, dropped = [], []
    for item in items:
        _, names = DESELECTED.get(item.path.name, ("", ()))
        if item.originalname in names:
            dropped.append(item)
        else:
            kept.append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


@pytest.fixture(autouse=True)
def home_is_a_temp_dir(monkeypatch, tmp_path_factory):
    """No test reads the real home directory."""
    home = str(tmp_path_factory.mktemp("home"))
    monkeypatch.setenv("HOME", home)
    monkeypatch.setenv("USERPROFILE", home)  # Path.home() on Windows


@pytest.fixture(autouse=True)
def extensionless_programs(monkeypatch):
    """Windows: let shutil.which find the tests' extensionless stand-in programs, as on POSIX."""
    if os.name == "nt":
        monkeypatch.setenv("PATHEXT", ".;" + os.environ.get("PATHEXT", ".EXE"))


@pytest.fixture
def run_x(capsys):
    """Run `x ARGV` in-process against a fake transport: returns (exit code, envelope, stdout+stderr)."""
    def run(argv, transport, environ=None):
        ctx = entry.Context(environ={} if environ is None else environ, transport=transport, sleep=lambda s: None)
        code = entry.main(["x", *argv], ctx)
        out, err = capsys.readouterr()
        lines = out.splitlines()
        assert len(lines) == 1, out
        return code, json.loads(lines[0]), out + err

    return run
