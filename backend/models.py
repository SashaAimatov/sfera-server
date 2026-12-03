from typing import Any, Dict, List, Optional
from pydantic import BaseModel


class SendCodeReq(BaseModel):
    email: str
    username: str


class RegisterReq(BaseModel):
    email: str
    username: str
    password: str
    code: str
    display_name: Optional[str] = None


class LoginReq(BaseModel):
    login: str
    password: str


class ChangePasswordReq(BaseModel):
    old_password: str
    new_password: str


class UpdateProfileReq(BaseModel):
    display_name: str
    bio: Optional[str] = ""
    avatar_color: Optional[str] = None
    avatar_url: Optional[str] = None
    banner_style: Optional[str] = None
    banner_url: Optional[str] = None
    accent_color: Optional[str] = None


class CreatePostReq(BaseModel):
    content: Optional[str] = ""
    media_url: Optional[str] = None
    media_type: Optional[str] = None


class ReactionReq(BaseModel):
    value: int


class CommentReq(BaseModel):
    content: Optional[str] = ""
    media_url: Optional[str] = None
    media_type: Optional[str] = None


class DirectChatReq(BaseModel):
    username: str


class GroupChatReq(BaseModel):
    title: str
    usernames: List[str]


class MessageReq(BaseModel):
    content: str


class PushSubscribeReq(BaseModel):
    endpoint: str
    p256dh: str
    auth: str


class SnapshotPayload(BaseModel):
    version: Optional[str] = "1.0"
    tables: Dict[str, List[Dict[str, Any]]]
