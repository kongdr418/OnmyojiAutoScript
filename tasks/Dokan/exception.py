"""Shared exceptions for both dynamically loaded and imported Dokan tasks."""


class DokanFinishedError(Exception):
    pass


class DokanNotStartedError(Exception):
    pass


class DokanAbandonPendingError(Exception):
    def __init__(self, submitted: bool = True):
        self.submitted = submitted
        super().__init__('dokan abandon is pending')
