################################################################################
# @Project: datainfra
# @File Path: src/datainfra/policy/schemes/__init__.py
# @Description: Protocol half of the policy layer: how one credential is
#               built. Grows with the number of authentication protocols,
#               never with the number of sources.
# @Creation Date: 2026-12-02
# @Last Update: 2026-12-02
################################################################################

################################################################################
# Import Libraries
################################################################################
# Local Modules
from datainfra.policy.schemes.api_key import ApiKey
from datainfra.policy.schemes.base import (
    AuthResult,
    AuthScheme,
    RequestSigner,
    TokenClient,
)
from datainfra.policy.schemes.basic import Basic
from datainfra.policy.schemes.bearer import Bearer
from datainfra.policy.schemes.hmac_signature import HmacSignature
from datainfra.policy.schemes.oauth2_client_credentials import (
    OAuth2ClientCredentials,
)

################################################################################
# Module Constants
################################################################################
__all__ = [
    "ApiKey",
    "AuthResult",
    "AuthScheme",
    "Basic",
    "Bearer",
    "HmacSignature",
    "OAuth2ClientCredentials",
    "RequestSigner",
    "TokenClient",
]
