"""Exercise the shim entry point with an inert cached-launcher fixture."""

import unittest
from pathlib import Path
from unittest.mock import patch

from codegraphagent import cli


class OfflineSmokeTest(unittest.TestCase):
    def test_cached_launcher_is_passed_to_proxy(self):
        launcher = Path("fixture-launcher")
        with (
            patch.object(cli.bootstrap, "cached_launcher", return_value=launcher),
            patch.object(cli.install_shim, "serve") as install,
            patch.object(cli.proxy, "run", return_value=7) as proxy,
        ):
            self.assertEqual(cli.main(), 7)
        install.assert_not_called()
        proxy.assert_called_once_with(launcher=launcher)


if __name__ == "__main__":
    unittest.main()
