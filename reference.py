# SPDX-FileCopyrightText: Copyright 2026 GARDENA GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ground-truth reference packets, derived from a clean decode of each sample file.

The recordings carry no stored reference payload bits -- only expected packet lengths
(`sample_files.fileinfo`). This decodes each file with no impairment and keeps the
resulting payloads as ground truth for the bit error rate measurement in
`test_single_channel_noise.py`, after checking each one against the frame check sequence
the receiver already computes -- for both the coded and the uncoded path, now that both
validate it (gr-wisun's `pdu_fec_decode` and `pdu_fcs_check`). Only a decode that holds
every packet, each with a valid frame check sequence, is used: a wrong or missing reference
would distort every bit error count downstream.
"""

from functools import cache

from receiver import single_channel_packet_receiver
from sample_files import fileinfo, uses_fec

# Decimations to try for the clean reference decode, in order. A decode that misses a packet
# is not usable: a packet missing from the references is matched against another of the
# same length instead, which counts as bit errors in a packet that is in fact intact. Which
# decimation receives everything depends on the recording - receiver acquisition still
# loses the odd packet on a clean signal - so the first that does is taken.
DECIMATIONS = (2, 4, 5, 1)


def clean_decode(filename, decimation):
    """Decode `filename` without impairment and return (payloads, FCS verdicts)."""
    _, sample_rate, frequency_offset, channel_spacing, symbol_rate, _, phy_mode_id = fileinfo[filename]
    rx = single_channel_packet_receiver(filename,
                                        sample_rate=sample_rate,
                                        frequency_offset=frequency_offset,
                                        channel_spacing=channel_spacing,
                                        decimation=decimation,
                                        samples_per_symbol=sample_rate // decimation // symbol_rate,
                                        gated_power_squelch=False,
                                        fec=uses_fec(phy_mode_id))
    rx.process()
    return [bytes(message) for message in rx.get_all_messages()], rx.get_fcs_verdicts()


@cache
def reference_packets(filename):
    """Return the payloads of a complete clean decode of `filename`, verified by frame check sequence."""
    _, sample_rate, _, _, symbol_rate, expected_lengths, _ = fileinfo[filename]
    for decimation in DECIMATIONS:
        if sample_rate // decimation % symbol_rate:
            continue
        messages, verdicts = clean_decode(filename, decimation)
        if [len(message) for message in messages] == expected_lengths and all(verdicts):
            return messages
    # Loudly, rather than quietly returning a thinner reference set: every bit error
    # measured later is counted against these, so a missing or corrupted one would distort
    # that measurement invisibly while the tests still passed.
    raise AssertionError(f"{filename}: no clean decode at decimations {DECIMATIONS} received every packet "
                         "with a valid frame check sequence")


def hamming_distance(a, b):
    """Count differing bits between two byte sequences of the same length."""
    return sum((x ^ y).bit_count() for x, y in zip(a, b, strict=True))


def best_match(payload, references):
    """Return the reference with the smallest Hamming distance to `payload`.

    Only references of the same length as `payload` are considered, since a Hamming
    distance needs equal-length operands; this also naturally disambiguates recordings
    that hold several packets of the same length, such as repeated pings or ACKs. Returns
    `None` if no reference shares `payload`'s length.
    """
    candidates = [reference for reference in references if len(reference) == len(payload)]
    if not candidates:
        return None
    return min(candidates, key=lambda reference: hamming_distance(payload, reference))
