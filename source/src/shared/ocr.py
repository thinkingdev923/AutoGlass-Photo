"""How many CPU threads one OCR call may use."""
import os


def ocr_threads():
    """Use more than one core, leave one free for the window, and stop at four.

    Two threads was the old cap. A laptop should not give every core to one
    reading, so a machine with only one or two cores stays at two, and a
    larger machine never goes past four.
    """
    cores = os.cpu_count() or 2
    if cores <= 2:
        return 2
    return min(cores - 1, 4)


def rapid_settings():
    return {"intra_op_num_threads": ocr_threads(), "inter_op_num_threads": 1}
