################################################################################
# @Project: datainfra
# @File Path: src/datainfra/contract/secret.py
# @Description: Credential wrapper that refuses to leak its value through
#               repr, str or accidental logging.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
from typing import Final

# Local Modules
from datainfra.contract.errors import SpecError

################################################################################
# Module Constants
################################################################################
# 掩码是公开常量，测试与文档都引用它，避免各写一份
MASK: Final[str] = "***"


################################################################################
# Module Classes
################################################################################
class Secret:
    """
    Hold a credential without exposing it.

    Every path that could print a value is masked: ``repr``, ``str`` and the
    error messages built by this library. The raw value is reachable only
    through :meth:`reveal`, so a grep for ``reveal`` lists every place that
    touches the secret in clear text.

    :param value: Credential value; must be a non-empty string.
    :param name: Variable or key name, safe to print and useful in errors.
    :raises SpecError: If the value is empty or not a string.
    """

    ############################################################################
    # Class Attributes
    ############################################################################
    __slots__ = ("_value", "_name")

    ############################################################################
    # Constructor Method
    ############################################################################
    def __init__(self, value: str, *, name: str = "") -> None:
        """
        Store the value and its printable name.

        :param value: Credential value; must be a non-empty string.
        :param name: Variable or key name, safe to print.
        :raises SpecError: If the value is empty or not a string.
        """
        # 只校验形态，不回显内容：异常也会进日志，任何取值都可能泄漏
        if not isinstance(value, str) or not value:
            raise SpecError(
                f"credential {name or '<unnamed>'!r} must be a non-empty string"
            )

        # 直接存字符串，不做编码转换：调用方负责给出正确形态
        self._value = value
        self._name = name

    ############################################################################
    # Default Methods
    ############################################################################
    def __repr__(self) -> str:
        """
        Return a masked representation.

        :return: Representation naming the secret and masking the value.
        """
        # name 是变量名而非值，可以安全打印，便于定位是哪一个凭据
        return f"Secret(name={self._name!r}, value={MASK})"

    def __str__(self) -> str:
        """
        Return the mask instead of the value.

        :return: The mask.
        """
        # 任何 f-string 误用都只会打印掩码
        return MASK

    def __bool__(self) -> bool:
        """
        Report whether a value is present.

        :return: Always ``True``; empty secrets cannot be constructed.
        """
        # 构造期已拒绝空值，这里只需让真值判断可用
        return True

    ############################################################################
    # Core Instance Methods
    ############################################################################
    def reveal(self) -> str:
        """
        Return the raw value.

        Call sites of this method are the complete list of places that handle
        the secret in clear text.

        :return: Raw credential value.
        """
        # 唯一出口：审计时 grep 本方法名即可定位全部明文接触点
        return self._value

    ############################################################################
    # Utility Methods
    ############################################################################
    @property
    def name(self) -> str:
        """
        Return the printable name of the secret.

        :return: Variable or key name, empty when unnamed.
        """
        # 供错误消息与日志标注来源，不含任何密文
        return self._name
