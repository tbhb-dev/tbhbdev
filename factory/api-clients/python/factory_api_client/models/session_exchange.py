from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.session_exchange_provider import SessionExchangeProvider

T = TypeVar("T", bound="SessionExchange")


@_attrs_define
class SessionExchange:
    """
    Attributes:
        provider (SessionExchangeProvider):
        code (str):
        verifier (str):
        redirect_uri (str):
    """

    provider: SessionExchangeProvider
    code: str
    verifier: str
    redirect_uri: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        provider = self.provider.value

        code = self.code

        verifier = self.verifier

        redirect_uri = self.redirect_uri

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "provider": provider,
                "code": code,
                "verifier": verifier,
                "redirect_uri": redirect_uri,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        provider = SessionExchangeProvider(d.pop("provider"))

        code = d.pop("code")

        verifier = d.pop("verifier")

        redirect_uri = d.pop("redirect_uri")

        session_exchange = cls(
            provider=provider,
            code=code,
            verifier=verifier,
            redirect_uri=redirect_uri,
        )

        session_exchange.additional_properties = d
        return session_exchange

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
