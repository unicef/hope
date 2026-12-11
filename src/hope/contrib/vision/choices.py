from enum import StrEnum


class VisionLogEntryType(StrEnum):
    API_CALL = "api-call"
    PUSH_NOTIFICATION = "push-notification"
    STATUS_NOTIFICATION = "status-notification"
    CLOSURE_NOTIFICATION = "closure-notification"


class VisionStatus(StrEnum):
    NOT_SENT = "NOT_SENT"
    SEND_FAILED = "SEND_FAILED"
    WAITING_FOR_CALLBACK = "WAITING_FOR_CALLBACK"
    PP_CREATED = "PP_CREATED"
    CALLBACK_FAILED = "CALLBACK_FAILED"
    FC_NOT_FOUND = "FC_NOT_FOUND"
    FC_ASSOCIATED = "FC_ASSOCIATED"
    RELEASED = "RELEASED"


class VisionCallbackResult(StrEnum):
    SUCCESS = "SUCCESS"
    FC_CREATE = "FC CREATE"


VISION_SUCCESSFUL_CALLBACK_RESULTS = frozenset({VisionCallbackResult.SUCCESS, VisionCallbackResult.FC_CREATE})


VISION_RECOVERABLE_STATUSES = frozenset(
    {
        VisionStatus.SEND_FAILED.value,
        VisionStatus.WAITING_FOR_CALLBACK.value,
        VisionStatus.PP_CREATED.value,
        VisionStatus.CALLBACK_FAILED.value,
        VisionStatus.FC_NOT_FOUND.value,
    }
)

VISION_CREATION_ACKNOWLEDGEMENT_MUTABLE_STATUSES = frozenset(
    {
        VisionStatus.SEND_FAILED.value,
        VisionStatus.WAITING_FOR_CALLBACK.value,
        VisionStatus.PP_CREATED.value,
    }
)

VISION_SEND_MUTABLE_STATUSES = frozenset(
    {
        VisionStatus.NOT_SENT.value,
        VisionStatus.SEND_FAILED.value,
        VisionStatus.WAITING_FOR_CALLBACK.value,
    }
)


class VisionErrorCode(StrEnum):
    FC_AMBIGUOUS = "FC_AMBIGUOUS"
    FC_CONFLICT = "FC_CONFLICT"
    VISION_STATUS_FAILED = "VISION_STATUS_FAILED"
