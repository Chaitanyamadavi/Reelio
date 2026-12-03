class ProjectError(Exception):
    """An expected failure while working with local projects."""


class ProjectNotFound(ProjectError):
    pass


class StorageError(ProjectError):
    pass


class InvalidMedia(ProjectError):
    pass


class MediaTooLarge(ProjectError):
    pass


class ProbeUnavailable(ProjectError):
    pass


class InvalidEdit(ProjectError):
    pass


class EditConflict(ProjectError):
    pass


class ExportNotFound(ProjectError):
    pass


class UnsupportedExport(ProjectError):
    pass
