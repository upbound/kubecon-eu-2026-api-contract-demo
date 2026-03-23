import base64

from .model.io.upbound.dev.meta.compositiontest import v1alpha1 as compositiontest
from .model.io.k8s.apimachinery.pkg.apis.meta import v1 as metav1
from .model.io.k8s.apimachinery.pkg.apis.core.meta import v1 as corev1meta
from .model.io.k8s.api.core import v1 as corev1
from .model.io.upbound.platform.azure.sqlinstance import v1alpha1 as sqlinstancev1alpha1
from .model.io.crossplane.m.sql.mysql.providerconfig import v1alpha1 as mysqlpcv1alpha1
from .model.io.crossplane.m.sql.mysql.database import v1alpha1 as mysqldatabasev1alpha1
from .model.io.crossplane.m.sql.mysql.user import v1alpha1 as mysqluserv1alpha1
from .model.io.crossplane.m.sql.mysql.grant import v1alpha1 as mysqlgrantv1alpha1

# Contract test: validates the XRD boundary between Team Infrastructure (SQLInstance,
# provider-azure) and Team Application (AppDatabase, provider-sql).
# CI catches breaking changes before they reach consumers — no cluster required.
#
# If Team Infra renames spec.writeConnectionSecretToRef.name, this test fails here,
# not in production across 50+ consumer teams.

_ENDPOINT = "prod-db-mysql.mysql.database.azure.com"
_USERNAME_B64 = base64.b64encode(b"mysqladmin").decode()
_PASSWORD_B64 = base64.b64encode(b"some-password").decode()

# Simulate Team Infra's published SQLInstance XR (provider-azure side).
# status.endpoint + status.port are the stable XRD contract fields Team Infra publishes.
# spec.writeConnectionSecretToRef.name names the infrastructure connection secret.
sql_instance = sqlinstancev1alpha1.SQLInstance(
    apiVersion="azure.platform.upbound.io/v1alpha1",
    kind="SQLInstance",
    metadata=metav1.ObjectMeta(
        name="prod-db-mysql",
        namespace="default",
        labels={"azure.platform.upbound.io/network-id": "prod-net"},
    ),
    spec=sqlinstancev1alpha1.Spec(
        crossplane=sqlinstancev1alpha1.Crossplane(
            compositionSelector=sqlinstancev1alpha1.CompositionSelector(
                matchLabels={"dbengine": "mysql"},
            ),
        ),
        parameters=sqlinstancev1alpha1.Parameters(
            region="germanywestcentral",
            storageGB=32,
            version="8.0.21",
            networkRef=sqlinstancev1alpha1.NetworkRef(id="prod-net"),
            passwordSecretRef=sqlinstancev1alpha1.PasswordSecretRef(
                name="mysql-admin-password",
                key="password",
            ),
        ),
        writeConnectionSecretToRef=sqlinstancev1alpha1.WriteConnectionSecretToRef(
            name="prod-db-credentials",
        ),
    ),
    status=sqlinstancev1alpha1.Status(
        endpoint=_ENDPOINT,
        port="3306",
    ),
)

# Simulate the infrastructure connection secret published by Team Infra's SQLInstance.
# Contains username + password for the MySQL admin account.
creds_secret = corev1.Secret(
    apiVersion="v1",
    kind="Secret",
    metadata=corev1meta.ObjectMeta(
        name="prod-db-credentials",
        namespace="default",
    ),
    data={
        "username": _USERNAME_B64,
        "password": _PASSWORD_B64,
    },
)

# Expected: derived secret combining endpoint/port from XR status with
# username/password from the infrastructure connection secret.
# provider-sql ProviderConfig reads endpoint (not host), port, username, password.
derived_secret = corev1.Secret(
    apiVersion="v1",
    kind="Secret",
    metadata=corev1meta.ObjectMeta(
        name="orders-db-mysql-creds",
        namespace="default",
        annotations={
            "crossplane.io/composition-resource-name": "mysql-creds",
        },
    ),
    data={
        "endpoint": base64.b64encode(_ENDPOINT.encode()).decode(),
        "port": base64.b64encode(b"3306").decode(),
        "username": _USERNAME_B64,
        "password": _PASSWORD_B64,
    },
)

# Expected: ProviderConfig pointing at the derived secret (not the infra secret directly)
provider_config = mysqlpcv1alpha1.ProviderConfig(
    apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
    kind="ProviderConfig",
    metadata=metav1.ObjectMeta(
        name="orders-db-mysql",
        namespace="default",
    ),
    spec=mysqlpcv1alpha1.Spec(
        credentials=mysqlpcv1alpha1.Credentials(
            source="MySQLConnectionSecret",
            connectionSecretRef=mysqlpcv1alpha1.ConnectionSecretRef(
                name="orders-db-mysql-creds",
            ),
        ),
        tls="preferred",
    ),
)

# Expected: named database created inside the existing FlexibleServer
database = mysqldatabasev1alpha1.Database(
    apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
    kind="Database",
    metadata=metav1.ObjectMeta(name="orders", namespace="default"),
    spec=mysqldatabasev1alpha1.Spec(
        forProvider=mysqldatabasev1alpha1.ForProvider(),
        providerConfigRef=mysqldatabasev1alpha1.ProviderConfigRef(
            kind="ProviderConfig",
            name="orders-db-mysql",
        ),
    ),
)

# Expected: app-scoped user
user = mysqluserv1alpha1.User(
    apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
    kind="User",
    metadata=metav1.ObjectMeta(
        name="orders-db-orders-svc",
        namespace="default",
        annotations={"crossplane.io/external-name": "orders-svc"},
    ),
    spec=mysqluserv1alpha1.Spec(
        forProvider=mysqluserv1alpha1.ForProvider(
            passwordSecretRef=mysqluserv1alpha1.PasswordSecretRef(
                name="orders-svc-password",
                namespace="default",
                key="password",
            ),
        ),
        writeConnectionSecretToRef=mysqluserv1alpha1.WriteConnectionSecretToRef(
            name="orders-db-credentials",
            namespace="default",
        ),
        providerConfigRef=mysqluserv1alpha1.ProviderConfigRef(
            kind="ProviderConfig",
            name="orders-db-mysql",
        ),
    ),
)

# Expected: grant with default CRUD privileges
grant = mysqlgrantv1alpha1.Grant(
    apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
    kind="Grant",
    metadata=metav1.ObjectMeta(
        name="orders-db-orders-svc-orders",
        namespace="default",
    ),
    spec=mysqlgrantv1alpha1.Spec(
        forProvider=mysqlgrantv1alpha1.ForProvider(
            privileges=["SELECT", "INSERT", "UPDATE", "DELETE"],
            userRef=mysqlgrantv1alpha1.UserRef(name="orders-db-orders-svc"),
            databaseRef=mysqlgrantv1alpha1.DatabaseRef(name="orders"),
        ),
        providerConfigRef=mysqlgrantv1alpha1.ProviderConfigRef(
            kind="ProviderConfig",
            name="orders-db-mysql",
        ),
    ),
)

test = compositiontest.CompositionTest(
    metadata=metav1.ObjectMeta(name="test-appdatabase"),
    spec=compositiontest.Spec(
        compositionPath="apis/appdatabases/composition.yaml",
        xrPath="examples/appdatabase-xr.yaml",
        xrdPath="apis/appdatabases/definition.yaml",
        # Phase 1: SQLInstance XR with status.endpoint + status.port (Team Infra contract)
        # Phase 2: infrastructure connection secret (username + password)
        extraResources=[
            sql_instance.model_dump(exclude_unset=True, by_alias=True),
            creds_secret.model_dump(exclude_unset=True, by_alias=True),
        ],
        assertResources=[
            derived_secret.model_dump(exclude_unset=True, by_alias=True),
            provider_config.model_dump(exclude_unset=True, by_alias=True),
            database.model_dump(exclude_unset=True, by_alias=True),
            user.model_dump(exclude_unset=True, by_alias=True),
            grant.model_dump(exclude_unset=True, by_alias=True),
        ],
        timeoutSeconds=120,
        validate=False,
    ),
)

items = [test.model_dump(exclude_unset=True, by_alias=True)]
