"""Output log for development"""

import datetime
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Disabled when not set, because the log contains user questions and answers.
ENABLE_LOG_DEV = os.getenv("ENABLE_LOG_DEV", "False")


class LogDev:
    """Log class for development

    Outputs development logs.

    Methods:
      print: Outputs logs.
    """

    def __init__(self):
        """constructor"""
        pass

    def print(self, msg):
        """Output log

        output log

        Args:
            msg (string): The message to write to the log

        Examples:
            log = LogDev()

            log.print("This is a test message.")

        Note:
            When the value of the environment variable ENABLE_LOG_DEV is True, the development log is output. When the value is False or other values, the log is not output.
        """
        if ENABLE_LOG_DEV.lower() == "true":
            print(msg)

    def dump(self, name, text):
        """Save a text to a file for investigation

        Used to inspect a prompt that caused an error (e.g. a content filter error).

        Args:
            name (string): Name that identifies the dump (used in the file name)
            text (string): The text to save

        Returns:
            str | None: The path of the saved file. None when the log is disabled or saving failed.

        Note:
            Like print(), this works only when ENABLE_LOG_DEV is True, because the text contains
            user questions and search results. Files are saved in LOG_DEV_DUMP_DIR
            (default: log_dev_dumps), which is ignored by git.
        """
        if ENABLE_LOG_DEV.lower() != "true":
            return None
        try:
            dump_dir = Path(os.getenv("LOG_DEV_DUMP_DIR", "log_dev_dumps"))
            dump_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            path = dump_dir / f"{timestamp}_{name}.txt"
            path.write_text(str(text), encoding="utf-8")
            print(f"Saved dump: {path}")
            return str(path)
        except OSError as err:
            # The dump is only for investigation. It must not break the main process.
            print(f"Failed to save dump: {err}")
            return None
