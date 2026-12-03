from threading import Lock

# Export, transcription and media analysis compete for the same local hardware.
heavy_work = Lock()
