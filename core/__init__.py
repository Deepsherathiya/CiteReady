"""Pipeline modules. Each one does one step of the audit."""

import warnings

# trafilatura imports urllib3's optional SOCKS module, which warns when PySocks isn't installed.
# We never use a SOCKS proxy, so the warning is noise in every script and test run.
warnings.filterwarnings("ignore", message=r"SOCKS support in urllib3")
