"""JMI Control Board — independent supervisor for the AI Job Market Intelligence Django project.

It never imports the Django project. It interacts with it only through the runtime contract
(see contract.py): config.toml, the run/ directory (PID state, heartbeats, stop files,
netpolicy.json), log files, subprocess commands and HTTP health endpoints.
"""
__version__ = "1.0.0"
