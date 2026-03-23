import base64

from crossplane.function import resource
from crossplane.function.proto.v1 import run_function_pb2 as fnv1

from .model.io.upbound.platform.azure.appdatabase import v1alpha1 as appdatabasev1alpha1
from .model.io.upbound.platform.azure.sqlinstance import v1alpha1 as sqlinstancev1alpha1
from .model.io.crossplane.m.sql.mysql.providerconfig import v1alpha1 as mysqlpcv1alpha1
from .model.io.crossplane.m.sql.mysql.database import v1alpha1 as mysqldatabasev1alpha1
from .model.io.crossplane.m.sql.mysql.user import v1alpha1 as mysqluserv1alpha1
from .model.io.crossplane.m.sql.mysql.grant import v1alpha1 as mysqlgrantv1alpha1
from .model.io.k8s.apimachinery.pkg.apis.meta import v1 as metav1
from .model.io.k8s.apimachinery.pkg.apis.core.meta import v1 as corev1meta
from .model.io.k8s.api.core import v1 as corev1


def compose(req: fnv1.RunFunctionRequest, rsp: fnv1.RunFunctionResponse):
    observed_xr = appdatabasev1alpha1.AppDatabase(
        **resource.struct_to_dict(req.observed.composite.resource)
    )

    assert observed_xr.metadata is not None
    assert observed_xr.metadata.name is not None
    assert observed_xr.metadata.namespace is not None
    assert observed_xr.spec is not None
    assert observed_xr.spec.parameters is not None
    assert observed_xr.spec.writeConnectionSecretToRef is not None

    params = observed_xr.spec.parameters
    sql_instance_name = params.sqlInstanceRef.name
    database_name = params.databaseName
    user_name = params.userName
    privileges = params.privileges or ["SELECT", "INSERT", "UPDATE", "DELETE"]
    namespace = observed_xr.metadata.namespace
    xr_name = observed_xr.metadata.name
    connection_secret_name = observed_xr.spec.writeConnectionSecretToRef.name
    assert params.userPasswordSecretRef is not None
    user_pw_ref = params.userPasswordSecretRef

    # Phase 1: always declare the SQLInstance requirement.
    # Namespace is required for namespaced XRs (Crossplane v2).
    selector = fnv1.ResourceSelector()
    selector.api_version = "azure.platform.upbound.io/v1alpha1"
    selector.kind = "SQLInstance"
    selector.match_name = sql_instance_name
    selector.namespace = namespace
    rsp.requirements.extra_resources["sqlinstance"].CopyFrom(selector)

    sql_instance = None
    if "sqlinstance" in req.extra_resources:
        items = req.extra_resources["sqlinstance"].items
        if items:
            sql_instance = sqlinstancev1alpha1.SQLInstance(
                **resource.struct_to_dict(items[0].resource)
            )

    if sql_instance is None:
        rsp.desired.composite.ready = fnv1.READY_FALSE
        return

    # Phase 2: SQLInstance available.
    # Also request its connection secret for username/password credentials.
    assert sql_instance.spec is not None
    assert sql_instance.spec.writeConnectionSecretToRef is not None
    assert sql_instance.metadata is not None

    infra_secret_name = sql_instance.spec.writeConnectionSecretToRef.name
    infra_secret_namespace = sql_instance.metadata.namespace or namespace

    creds_selector = fnv1.ResourceSelector()
    creds_selector.api_version = "v1"
    creds_selector.kind = "Secret"
    creds_selector.match_name = infra_secret_name
    creds_selector.namespace = infra_secret_namespace
    rsp.requirements.extra_resources["sqlinstance-creds"].CopyFrom(creds_selector)

    creds_data = {}
    if "sqlinstance-creds" in req.extra_resources:
        creds_items = req.extra_resources["sqlinstance-creds"].items
        if creds_items:
            creds_dict = resource.struct_to_dict(creds_items[0].resource)
            creds_data = creds_dict.get("data", {})

    if not creds_data:
        rsp.desired.composite.ready = fnv1.READY_FALSE
        return

    # Phase 3: SQLInstance ready, credentials available, and endpoint published.
    # Read connectivity metadata from XR status — the stable XRD contract fields
    # published by Team Infrastructure. Credentials come from the connection secret.
    assert sql_instance.status is not None
    endpoint = sql_instance.status.endpoint or ""
    port = sql_instance.status.port or "3306"

    if not endpoint:
        rsp.desired.composite.ready = fnv1.READY_FALSE
        return

    provider_config_name = f"{xr_name}-mysql"
    derived_creds_name = f"{xr_name}-mysql-creds"
    user_resource_name = f"{xr_name}-{user_name}"

    # Derived secret: endpoint + port from XR status, username + password from
    # the infrastructure connection secret. This gives provider-sql the keys it needs.
    derived_secret = corev1.Secret(
        apiVersion="v1",
        kind="Secret",
        metadata=corev1meta.ObjectMeta(
            name=derived_creds_name,
            namespace=namespace,
            annotations={
                "crossplane.io/composition-resource-name": "mysql-creds",
            },
        ),
        data={
            "endpoint": base64.b64encode(endpoint.encode()).decode(),
            "port": base64.b64encode(port.encode()).decode(),
            "username": creds_data.get("username", ""),
            "password": creds_data.get("password", ""),
        },
    )
    resource.update(
        rsp.desired.resources["mysql-creds"],
        derived_secret.model_dump(exclude_unset=True, by_alias=True),
    )
    rsp.desired.resources["mysql-creds"].ready = fnv1.READY_TRUE

    # ProviderConfig: points at the derived secret with provider-sql compatible keys
    provider_config = mysqlpcv1alpha1.ProviderConfig(
        apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
        kind="ProviderConfig",
        metadata=metav1.ObjectMeta(
            name=provider_config_name,
            namespace=namespace,
            annotations={
                "crossplane.io/composition-resource-name": "providerconfig",
            },
        ),
        spec=mysqlpcv1alpha1.Spec(
            credentials=mysqlpcv1alpha1.Credentials(
                source="MySQLConnectionSecret",
                connectionSecretRef=mysqlpcv1alpha1.ConnectionSecretRef(
                    name=derived_creds_name,
                ),
            ),
            tls="preferred",
        ),
    )
    resource.update(
        rsp.desired.resources["providerconfig"],
        provider_config.model_dump(exclude_unset=True, by_alias=True),
    )
    rsp.desired.resources["providerconfig"].ready = fnv1.READY_TRUE

    # Database: creates the named database inside the existing FlexibleServer
    database = mysqldatabasev1alpha1.Database(
        apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
        kind="Database",
        metadata=metav1.ObjectMeta(
            name=database_name,
            namespace=namespace,
            annotations={"crossplane.io/composition-resource-name": "database"},
        ),
        spec=mysqldatabasev1alpha1.Spec(
            forProvider=mysqldatabasev1alpha1.ForProvider(),
            providerConfigRef=mysqldatabasev1alpha1.ProviderConfigRef(
                kind="ProviderConfig",
                name=provider_config_name,
            ),
        ),
    )
    resource.update(
        rsp.desired.resources["database"],
        database.model_dump(exclude_unset=True, by_alias=True),
    )

    # User: app-scoped database user
    user = mysqluserv1alpha1.User(
        apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
        kind="User",
        metadata=metav1.ObjectMeta(
            name=user_resource_name,
            namespace=namespace,
            annotations={
                "crossplane.io/composition-resource-name": "user",
                "crossplane.io/external-name": user_name,
            },
        ),
        spec=mysqluserv1alpha1.Spec(
            forProvider=mysqluserv1alpha1.ForProvider(
                passwordSecretRef=mysqluserv1alpha1.PasswordSecretRef(
                    name=user_pw_ref.name,
                    namespace=user_pw_ref.namespace,
                    key=user_pw_ref.key or "password",
                ),
            ),
            writeConnectionSecretToRef=mysqluserv1alpha1.WriteConnectionSecretToRef(
                name=connection_secret_name,
                namespace=namespace,
            ),
            providerConfigRef=mysqluserv1alpha1.ProviderConfigRef(
                kind="ProviderConfig",
                name=provider_config_name,
            ),
        ),
    )
    resource.update(
        rsp.desired.resources["user"],
        user.model_dump(exclude_unset=True, by_alias=True),
    )

    # Grant: privileges on the database to the user
    grant = mysqlgrantv1alpha1.Grant(
        apiVersion="mysql.sql.m.crossplane.io/v1alpha1",
        kind="Grant",
        metadata=metav1.ObjectMeta(
            name=f"{xr_name}-{user_name}-{database_name}",
            namespace=namespace,
            annotations={"crossplane.io/composition-resource-name": "grant"},
        ),
        spec=mysqlgrantv1alpha1.Spec(
            forProvider=mysqlgrantv1alpha1.ForProvider(
                privileges=privileges,
                userRef=mysqlgrantv1alpha1.UserRef(name=user_resource_name),
                databaseRef=mysqlgrantv1alpha1.DatabaseRef(name=database_name),
            ),
            providerConfigRef=mysqlgrantv1alpha1.ProviderConfigRef(
                kind="ProviderConfig",
                name=provider_config_name,
            ),
        ),
    )
    resource.update(
        rsp.desired.resources["grant"],
        grant.model_dump(exclude_unset=True, by_alias=True),
    )
