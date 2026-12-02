################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/engine/credentials.py
# @Description: Credential resolution: explicit value first, environment
#               variable second, typed failure last.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Standard Libraries
import os
import re
from collections.abc import Mapping
from typing import Final

# Local Modules
from datainfra.contract.errors import MissingCredentialError, SpecError
from datainfra.contract.secret import Secret

################################################################################
# Module Constants
################################################################################
# 环境变量统一前缀：所有凭据都在这一个命名空间下，便于容器与 CI 注入
ENV_PREFIX: Final[str] = "DATAINFRA"

# 环境变量只允许大写字母、数字与下划线
_NAME_SEPARATOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9]+")


################################################################################
# Module Functions
################################################################################
def env_variable(source: str, name: str) -> str:
    """
    Build the environment variable name for one credential.

    :param source: Source identifier, e.g. ``vendorx``.
    :param name: Credential name, e.g. ``client_secret``.
    :return: Name such as ``DATAINFRA_VENDORX_CLIENT_SECRET``.
    """
    # 分段拼接再整体大写，源 id 里的连字符等字符统一折成下划线
    parts = [ENV_PREFIX, source, name]
    joined = "_".join(_NAME_SEPARATOR_PATTERN.sub("_", part) for part in parts)
    return joined.strip("_").upper()


def resolve_credential(
    *,
    source: str,
    name: str,
    value: str | Secret | None = None,
    environ: Mapping[str, str] | None = None,
) -> Secret:
    """
    Resolve one credential following the documented order.

    Explicit value wins; otherwise the conventional environment variable is
    read; otherwise :class:`MissingCredentialError` names the variable to set.
    The value never appears in an error or in ``repr``.

    :param source: Source identifier the credential belongs to.
    :param name: Credential name, used for messages and the variable name.
    :param value: Explicitly supplied value, ``None`` to fall back to the env.
    :param environ: Environment mapping, defaults to ``os.environ``.
    :return: Resolved credential.
    :raises MissingCredentialError: If neither source yields a value.
    :raises SpecError: If the explicit value is empty.
    """
    # 显式给值优先：调用方已经拿到了 secret，不必再去环境里找
    if isinstance(value, Secret):
        return value
    if value is not None:
        if not value:
            raise SpecError(f"credential {name!r} was supplied empty")
        return Secret(value, name=name)

    # 环境变量是 12-factor 的常规注入点，容器与 CI 都依赖它
    variable = env_variable(source, name)
    found = (os.environ if environ is None else environ).get(variable, "")
    if not found:
        raise MissingCredentialError(source, variable=variable)

    # 环境里读到的值同样包起来，避免日志里被顺手打印
    return Secret(found, name=variable)
