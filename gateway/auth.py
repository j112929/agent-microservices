"""Explicit demo auth or verified JWTs. Client claims cannot widen server permissions."""
import hmac
import os

import jwt
from fastapi import HTTPException
from tools.registry.core import Principal

DEFAULT_PERMISSIONS = 'search:read index:read profile:read inventory:read pricing:read metrics:read config:read logs:read quality:read job:write storage:write'


class Authentication:
    def __init__(self):
        self.mode = os.getenv('AUTH_MODE', 'demo')
        self.permissions = frozenset(os.getenv('API_PERMISSIONS', DEFAULT_PERMISSIONS).split())
        if self.mode not in {'demo', 'jwt'}:
            raise ValueError('AUTH_MODE must be demo or jwt')
        if self.mode == 'jwt':
            self.key = os.environ['JWT_PUBLIC_KEY'].replace('\\n', '\n')
            self.issuer, self.audience = os.environ['JWT_ISSUER'], os.environ['JWT_AUDIENCE']
            if not self.key or not self.issuer or not self.audience:
                raise ValueError('JWT key, issuer and audience are required')
            if not os.getenv('SERVICE_TOKEN'):
                raise ValueError('JWT mode requires SERVICE_TOKEN for internal service authentication')
            self.algorithm = os.getenv('JWT_ALGORITHM', 'RS256')
            if self.algorithm not in {'RS256', 'ES256'}:
                raise ValueError('only asymmetric JWT algorithms are allowed')

    def authenticate(self, authorization):
        if not authorization.startswith('Bearer '):
            raise HTTPException(401, 'bearer token required')
        token = authorization[7:]
        if self.mode == 'demo':
            if not hmac.compare_digest(token, os.getenv('API_TOKEN', 'local-development-token')):
                raise HTTPException(401, 'invalid credentials')
            return Principal('demo', self.permissions)
        try:
            claims = jwt.decode(token, self.key, algorithms=[self.algorithm], issuer=self.issuer,
                                audience=self.audience, options={'require': ['exp', 'iat', 'sub', 'iss', 'aud']})
            subject = claims['sub']
            scopes = claims.get('scope', '')
            if not isinstance(subject, str) or not subject or len(subject) > 100 or not isinstance(scopes, str):
                raise ValueError('invalid identity')
            return Principal(subject, frozenset(scopes.split()) & self.permissions)
        except (jwt.InvalidTokenError, ValueError):
            raise HTTPException(401, 'invalid or expired token') from None
