#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests with a wideband recording covering many channels at once.

These drive `multi_channel_receiver`, i.e. the polyphase channelizer and one receive chain
per channel, which the single-channel tests never reach. Two things about it only show up
here: the samples per symbol the channelizer leaves the chains with, and whether channels
the regulatory mask excludes are received at all.

Each measurement runs in its own process — a 35-channel flow graph over a 65 MB recording
leaves a lot behind; see `isolation.py`.
"""

import collections

import pytest
from gnuradio.wisun.configuration import WiSunConfiguration

from isolation import run_isolated
from pcapng import INTERFACE_DESCRIPTION_BLOCK, SECTION_HEADER_BLOCK, parse_stream
from receiver import multi_channel_packet_receiver
from sample_files import TRAIN_SAMPLES, expected_packet_count, multi_channel_fileinfo

# The oversampling the complete decode is asserted at: the default.
FULL_OVERSAMPLING = None

# A higher oversampling, which gets a floor of its own: it costs more CPU without receiving
# more real frames here.
HIGHER_OVERSAMPLING = 4

SAMPLES = sorted(multi_channel_fileinfo.keys())

# the trains are only sent on the channels the mask allows
MASK_EXCLUDED_SAMPLES = [filename for filename in SAMPLES if filename not in TRAIN_SAMPLES]


def receive(filename, oversampling):
    """Receive a recording and return its packets per channel plus the leading block counts."""
    sample = multi_channel_fileinfo[filename]
    config = WiSunConfiguration(sample.regulatory_domain, sample.channel_plan_id, sample.phy_mode_id)
    receiver = multi_channel_packet_receiver(filename, config, sample.sample_rate,
                                            sample.center_frequency, oversampling=oversampling)
    receiver.process()
    packets, counts = parse_stream(receiver.blocks())
    per_channel = collections.defaultdict(list)
    for packet in packets:
        per_channel[packet.channel].append(len(packet.payload))
    return {
        'per_channel': dict(per_channel),
        'total': len(packets),
        'bit_rates': sorted({packet.bit_rate for packet in packets}),
        'fcs_lengths': sorted({packet.fcs_length for packet in packets}),
        'crc_errors': sorted((packet.channel, len(packet.payload))
                             for packet in packets if packet.crc_error),
        'section_headers': counts[SECTION_HEADER_BLOCK],
        'interface_descriptions': counts[INTERFACE_DESCRIPTION_BLOCK],
        'clipped_input_samples': receiver.mcpr.clipping_detector.clipped_samples(),
        'duplicate_frames': receiver.mcpr.duplicate_monitor.duplicates(),
    }


@pytest.mark.parametrize("filename", SAMPLES)
def test_every_packet_is_received(filename):
    """Every packet of the recording must be received, on the right channel and intact."""
    sample = multi_channel_fileinfo[filename]
    result = run_isolated(receive, filename, FULL_OVERSAMPLING)

    assert result['per_channel'] == sample.expected_packets
    assert result['total'] == expected_packet_count(sample)


@pytest.mark.parametrize("filename", SAMPLES)
def test_a_higher_oversampling_receives_most_packets(filename):
    """A higher oversampling must stay close to the complete decode."""
    sample = multi_channel_fileinfo[filename]
    result = run_isolated(receive, filename, HIGHER_OVERSAMPLING)

    assert result['total'] >= sample.packets_at_oversampling_4


@pytest.mark.parametrize("filename", TRAIN_SAMPLES)
def test_a_train_is_received_once_on_every_channel_of_the_mask(filename):
    """A frame sent on every channel the mask allows must be received exactly once on each.

    The channels come from the Wi-SUN configuration rather than from the expected packets, so
    this also checks those against the channel plan.
    """
    sample = multi_channel_fileinfo[filename]
    config = WiSunConfiguration(sample.regulatory_domain, sample.channel_plan_id, sample.phy_mode_id)
    allowed = set(config.channels()) - set(config.channels_outside_mask())
    result = run_isolated(receive, filename, FULL_OVERSAMPLING)

    received = {channel: len(lengths) for channel, lengths in result['per_channel'].items()}
    assert received == dict.fromkeys(allowed, 1)


@pytest.mark.parametrize("filename", MASK_EXCLUDED_SAMPLES)
def test_channels_the_regulatory_mask_excludes_are_received(filename):
    """Packets on channels the mask excludes must be reported, not dropped.

    The recording holds some, and a sniffer that only listens where devices are allowed to
    transmit cannot say they were there.
    """
    sample = multi_channel_fileinfo[filename]
    config = WiSunConfiguration(sample.regulatory_domain, sample.channel_plan_id, sample.phy_mode_id)
    excluded = set(config.channels_outside_mask())
    assert excluded, "this recording's channel plan has no excluded channels to test with"

    result = run_isolated(receive, filename, FULL_OVERSAMPLING)
    received_outside_mask = excluded & set(result['per_channel'])

    assert received_outside_mask, f"no packet received on any of the excluded channels {sorted(excluded)}"
    assert received_outside_mask <= set(sample.expected_packets)


@pytest.mark.parametrize("filename", SAMPLES)
def test_the_pcapng_stream_is_well_formed(filename):
    """The stream must carry its leading blocks once, and the bit rate per packet.

    All channels share one pcapng header block, so there is one section header and one
    interface description for the whole stream; a section per channel invites a packet
    between another channel's section header and its interface description.
    """
    sample = multi_channel_fileinfo[filename]
    result = run_isolated(receive, filename, FULL_OVERSAMPLING)

    assert result['section_headers'] == 1
    assert result['interface_descriptions'] == 1

    config = WiSunConfiguration(sample.regulatory_domain, sample.channel_plan_id, sample.phy_mode_id)
    assert result['bit_rates'] == [config.radio_configuration().data_rate()]


@pytest.mark.parametrize("filename", SAMPLES)
def test_a_failed_frame_check_is_reported(filename):
    """A frame whose check sequence does not verify must be marked as such.

    The frame carries its own check sequence, so a reader can verify it; the receiver's
    verdict travels alongside in the packet flags. Without either, a corrupted frame reaches
    Wireshark looking exactly like a good one - which is how the copies in the high-gain
    recording would otherwise pass for real traffic.
    """
    sample = multi_channel_fileinfo[filename]
    result = run_isolated(receive, filename, FULL_OVERSAMPLING)

    assert result['crc_errors'] == sorted(sample.crc_error_packets)
    # the FCS width has to be declared, or a reader cannot find the check sequence at all
    assert result['fcs_lengths'] == [4]


@pytest.mark.parametrize("filename", SAMPLES)
def test_a_frame_received_twice_is_noticed(filename):
    """One transmission received on two channels at once must be reported.

    A bit-exact copy passes every check a single frame can be given - its FCS verifies,
    because the bytes are right - so the only thing that gives it away is having been
    received already. Everything is still passed on; this only warns.
    """
    sample = multi_channel_fileinfo[filename]
    result = run_isolated(receive, filename, FULL_OVERSAMPLING)

    assert result['duplicate_frames'] == sample.duplicate_frames
    # and nothing was dropped on account of it
    assert result['total'] == expected_packet_count(sample)


@pytest.mark.parametrize("filename", SAMPLES)
def test_clipping_is_noticed(filename):
    """A clipping input must be counted, and a clean one must not be.

    Nothing else in the receiver reacts to too much gain, so this is the only warning that
    the signal is being distorted before any of it is demodulated.
    """
    sample = multi_channel_fileinfo[filename]
    result = run_isolated(receive, filename, FULL_OVERSAMPLING)

    assert result['clipped_input_samples'] == sample.clipped_input_samples
