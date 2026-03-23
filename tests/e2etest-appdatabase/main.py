import os

from .model.io.upbound.dev.meta.e2etest import v1alpha1 as e2etest
from .model.io.k8s.apimachinery.pkg.apis.meta import v1 as metav1
from .model.io.k8s.apimachinery.pkg.apis.core.meta import v1 as corev1meta
from .model.io.k8s.api.core import v1 as corev1
from .model.io.upbound.m.azure.providerconfig import v1beta1 as azurepcv1beta1
from .model.io.upbound.platform.azure.network import v1alpha1 as networkv1alpha1
from .model.io.upbound.platform.azure.sqlinstance import v1alpha1 as sqlinstancev1alpha1
from .model.io.upbound.platform.azure.appdatabase import v1alpha1 as appdatabasev1alpha1

# E2E test: validates the full cross-team contract in a live control plane.
# Team Infrastructure provisions Network + SQLInstance (provider-azure).
# Team Application provisions AppDatabase (provider-sql) by referencing
# the SQLInstance by name — the only coupling between teams.

_REGION = "germanywestcentral"
_NAMESPACE = "default"

azure_creds = os.environ.get("UP_CLOUD_CREDENTIALS", "")

# --- Team Infrastructure resources ---

azure_secret = corev1.Secret(
    apiVersion="v1",
    kind="Secret",
    metadata=corev1meta.ObjectMeta(
        name="azure-creds",
        namespace=_NAMESPACE,
    ),
    stringData={"credentials": azure_creds},
)

azure_provider_config = azurepcv1beta1.ProviderConfig(
    apiVersion="azure.m.upbound.io/v1beta1",
    kind="ProviderConfig",
    metadata=metav1.ObjectMeta(name="default", namespace=_NAMESPACE),
    spec=azurepcv1beta1.Spec(
        credentials=azurepcv1beta1.Credentials(
            source="Secret",
            secretRef=azurepcv1beta1.SecretRef(
                key="credentials",
                name="azure-creds",
                namespace=_NAMESPACE,
            ),
        ),
    ),
)

# Team Infra: VNet with MySQL subnet delegation
network = networkv1alpha1.Network(
    apiVersion="azure.platform.upbound.io/v1alpha1",
    kind="Network",
    metadata=metav1.ObjectMeta(
        name="e2e-net-api-contract",
        namespace=_NAMESPACE,
    ),
    spec=networkv1alpha1.Spec(
        parameters=networkv1alpha1.Parameters(
            id="e2e-net-api-contract",
            region=_REGION,
            addressRange="10.0.0.0/16",
            generalSubnetRange="10.0.1.0/24",
            databaseSubnets=[
                networkv1alpha1.DatabaseSubnet(
                    addressRange="10.0.2.0/24",
                    serviceType="mysql",
                ),
            ],
            managementPolicies=["*"],
            providerConfigName="default",
        ),
    ),
)

# Team App: password for the app-scoped MySQL user — owned and managed by Team App
app_user_pw_secret = corev1.Secret(
    apiVersion="v1",
    kind="Secret",
    metadata=corev1meta.ObjectMeta(
        name="e2e-orders-svc-password",
        namespace=_NAMESPACE,
    ),
    stringData={"password": "AppUser2024!"},
)

# Team Infra: MySQL admin password — owned by Team Infra, never exposed to Team App
mysql_admin_secret = corev1.Secret(
    apiVersion="v1",
    kind="Secret",
    metadata=corev1meta.ObjectMeta(
        name="e2e-mysql-admin-password",
        namespace=_NAMESPACE,
    ),
    stringData={"password": "Upbound2024!"},
)

# Team Infra: SQLInstance XR — publishes spec.writeConnectionSecretToRef.name as the contract
sql_instance = sqlinstancev1alpha1.SQLInstance(
    apiVersion="azure.platform.upbound.io/v1alpha1",
    kind="SQLInstance",
    metadata=metav1.ObjectMeta(
        name="e2e-mysql-api-contract",
        namespace=_NAMESPACE,
    ),
    spec=sqlinstancev1alpha1.Spec(
        crossplane=sqlinstancev1alpha1.Crossplane(
            compositionSelector=sqlinstancev1alpha1.CompositionSelector(
                matchLabels={"dbengine": "mysql"},
            ),
        ),
        parameters=sqlinstancev1alpha1.Parameters(
            region=_REGION,
            storageGB=32,
            version="8.0.21",
            networkRef=sqlinstancev1alpha1.NetworkRef(id="e2e-net-api-contract"),
            passwordSecretRef=sqlinstancev1alpha1.PasswordSecretRef(
                name="e2e-mysql-admin-password",
                key="password",
            ),
            publicNetworkAccess="Enabled",
            firewallRules=[
                sqlinstancev1alpha1.FirewallRule(
                    name="allow-all",
                    startIpAddress="0.0.0.0",
                    endIpAddress="255.255.255.255",
                ),
            ],
        ),
        writeConnectionSecretToRef=sqlinstancev1alpha1.WriteConnectionSecretToRef(
            name="e2e-mysql-credentials",
        ),
    ),
)

# --- Team Application resources ---

# Team App: only knows the SQLInstance name — no VNet, no FlexibleServer details
app_database = appdatabasev1alpha1.AppDatabase(
    apiVersion="azure.platform.upbound.io/v1alpha1",
    kind="AppDatabase",
    metadata=metav1.ObjectMeta(
        name="e2e-orders-db-api-contract",
        namespace=_NAMESPACE,
    ),
    spec=appdatabasev1alpha1.Spec(
        parameters=appdatabasev1alpha1.Parameters(
            sqlInstanceRef=appdatabasev1alpha1.SqlInstanceRef(name="e2e-mysql-api-contract"),
            databaseName="orders",
            userName="orders-svc",
            userPasswordSecretRef=appdatabasev1alpha1.UserPasswordSecretRef(
                name="e2e-orders-svc-password",
                namespace=_NAMESPACE,
                key="password",
            ),
        ),
        writeConnectionSecretToRef=appdatabasev1alpha1.WriteConnectionSecretToRef(
            name="e2e-orders-db-credentials",
        ),
    ),
)

test = e2etest.E2ETest(
    metadata=metav1.ObjectMeta(name="e2etest-appdatabase"),
    spec=e2etest.Spec(
        crossplane=e2etest.Crossplane(
            autoUpgrade=e2etest.AutoUpgrade(channel="Rapid"),
        ),
        defaultConditions=["Ready"],
        extraResources=[
            azure_secret.model_dump(exclude_unset=True, by_alias=True),
            azure_provider_config.model_dump(exclude_unset=True, by_alias=True),
            mysql_admin_secret.model_dump(exclude_unset=True, by_alias=True),
            app_user_pw_secret.model_dump(exclude_unset=True, by_alias=True),
        ],
        manifests=[
            network.model_dump(exclude_unset=True, by_alias=True),
            sql_instance.model_dump(exclude_unset=True, by_alias=True),
            app_database.model_dump(exclude_unset=True, by_alias=True),
        ],
        skipDelete=True,
        timeoutSeconds=4500,
    ),
)

items = [test.model_dump(exclude_unset=True, by_alias=True)]
