//! Session-owned connections. Workers only publish candidates; session boundaries
//! install them, so notification receipt cannot change an approved invocation.
use super::*;
pub use rmcp::model::SubscriptionFilter;
use rmcp::{
    ClientHandler,
    model::*,
    service::{NotificationContext, Subscription, SubscriptionEnd},
};
use tokio::sync::{broadcast, oneshot, watch};
use tokio_util::sync::CancellationToken;

type Catalog = Vec<Arc<dyn crate::Tool>>;

/// Host-only event. Payloads are untrusted server data, never conversation input.
/// Receivers must handle `broadcast::error::RecvError::Lagged` by re-reading state.
#[derive(Clone, Debug)]
pub struct Notification {
    pub server: String,
    pub method: String,
    pub params: Value,
}

/// Latest bounded status for a server (no remote diagnostics or credentials).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Status {
    Connecting,
    Live { acknowledged: SubscriptionFilter },
    Legacy { acknowledged: SubscriptionFilter },
    Static,
    Stale,
    Reconnecting,
    Closed,
    Failed,
}

impl Status {
    pub fn label(&self) -> &'static str {
        match self {
            Self::Connecting => "connecting",
            Self::Live { acknowledged } if acknowledged.tools_list_changed == Some(true) => "live",
            Self::Live { .. } => "subscribed (tool refresh unavailable)",
            Self::Legacy { acknowledged } if acknowledged.tools_list_changed == Some(true) => {
                "legacy notifications"
            }
            Self::Legacy { .. } => "legacy (tool refresh unavailable)",
            Self::Static => "static catalog (subscriptions unavailable)",
            Self::Stale => "stale catalog (refresh rejected)",
            Self::Reconnecting => "reconnecting",
            Self::Closed => "subscription closed",
            Self::Failed => "connection or subscription failed",
        }
    }
}

#[derive(Clone, Debug)]
pub(super) struct Client {
    name: String,
    filter: SubscriptionFilter,
    dirty: watch::Sender<u64>,
    events: broadcast::Sender<Notification>,
}
impl Default for Client {
    fn default() -> Self {
        Self {
            name: String::new(),
            filter: SubscriptionFilter::builder().tools_list_changed().build(),
            dirty: watch::channel(0).0,
            events: broadcast::channel(64).0,
        }
    }
}
impl Client {
    fn event(&self, method: &str, params: impl Serialize) {
        if let Ok(params) = serde_json::to_value(params) {
            // Bound retained events, including potentially hostile log/resource URIs.
            if serde_json::to_vec(&params).is_ok_and(|v| v.len() <= 64 * 1024) {
                let _ = self.events.send(Notification {
                    server: self.name.clone(),
                    method: method.into(),
                    params,
                });
            }
        }
    }
    fn changed(&self) {
        self.dirty.send_modify(|n| *n = n.wrapping_add(1));
        self.event("notifications/tools/list_changed", serde_json::json!({}));
    }
    fn legacy(context: &NotificationContext<RoleClient>) -> bool {
        context
            .peer
            .peer_info()
            .is_some_and(|p| p.protocol_version != ProtocolVersion::V_2026_07_28)
    }
}
#[allow(deprecated)]
impl ClientHandler for Client {
    fn get_info(&self) -> ClientConfig {
        client_config()
    }
    async fn on_tool_list_changed(&self, context: NotificationContext<RoleClient>) {
        if Self::legacy(&context) && self.filter.tools_list_changed == Some(true) {
            self.changed();
        }
    }
    async fn on_prompt_list_changed(&self, context: NotificationContext<RoleClient>) {
        if Self::legacy(&context) && self.filter.prompts_list_changed == Some(true) {
            self.event("notifications/prompts/list_changed", serde_json::json!({}));
        }
    }
    async fn on_resource_list_changed(&self, context: NotificationContext<RoleClient>) {
        if Self::legacy(&context) && self.filter.resources_list_changed == Some(true) {
            self.event(
                "notifications/resources/list_changed",
                serde_json::json!({}),
            );
        }
    }
    async fn on_resource_updated(
        &self,
        params: ResourceUpdatedNotificationParam,
        context: NotificationContext<RoleClient>,
    ) {
        if Self::legacy(&context)
            && self
                .filter
                .resource_subscriptions
                .as_ref()
                .is_some_and(|uris| uris.contains(&params.uri))
        {
            self.event("notifications/resources/updated", params);
        }
    }
    async fn on_progress(
        &self,
        params: ProgressNotificationParam,
        _: NotificationContext<RoleClient>,
    ) {
        self.event("notifications/progress", params);
    }
    async fn on_logging_message(
        &self,
        params: LoggingMessageNotificationParam,
        _: NotificationContext<RoleClient>,
    ) {
        self.event("notifications/message", params);
    }
}

struct Connection {
    cancel: CancellationToken,
    catalog: watch::Receiver<Option<Catalog>>,
    status: watch::Receiver<Status>,
    rejected: bool,
    _catalog_keepalive: watch::Sender<Option<Catalog>>,
}
impl Drop for Connection {
    fn drop(&mut self) {
        self.cancel.cancel();
    }
}

pub(crate) struct Manager {
    connections: BTreeMap<String, Connection>,
    events: broadcast::Sender<Notification>,
}
impl Manager {
    pub(super) async fn connect(
        config: Config,
        workspace: &Path,
        root: Option<&Path>,
        mut filters: BTreeMap<String, SubscriptionFilter>,
    ) -> Result<Self> {
        let mut configured = config.subscriptions;
        configured.append(&mut filters);
        let mut filters = configured;
        ensure!(
            config.servers.len() <= 32,
            "At most 32 MCP servers are supported"
        );
        ensure!(
            filters.keys().all(|name| config.servers.contains_key(name)),
            "Subscription filter names an unknown MCP server"
        );
        let mut manager = Self {
            connections: BTreeMap::new(),
            events: broadcast::channel(64).0,
        };
        for (name, config) in config.servers {
            ensure!(
                !name.is_empty()
                    && name.len() <= 24
                    && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-'),
                "MCP server names must contain 1–24 ASCII letters, digits or hyphens"
            );
            if match &config {
                Server::Stdio(s) => s.disabled,
                Server::Http(s) => s.disabled,
            } {
                continue;
            }
            let filter = filters
                .remove(&name)
                .unwrap_or_else(|| SubscriptionFilter::builder().tools_list_changed().build());
            ensure!(
                serde_json::to_vec(&filter)?.len() <= 64 * 1024
                    && filter
                        .resource_subscriptions
                        .as_ref()
                        .is_none_or(|uris| uris.len() <= 256),
                "MCP subscription filter too large"
            );
            let (catalog_tx, catalog) = watch::channel(None);
            let (status_tx, status) = watch::channel(Status::Connecting);
            let (ready_tx, ready_rx) = oneshot::channel();
            let cancel = CancellationToken::new();
            let client = Client {
                name: name.clone(),
                filter,
                dirty: watch::channel(0).0,
                events: manager.events.clone(),
            };
            let connection = Connection {
                cancel: cancel.clone(),
                catalog,
                status,
                rejected: false,
                _catalog_keepalive: catalog_tx.clone(),
            };
            // Insert before awaiting: cancellation of setup drops all started workers.
            manager.connections.insert(name.clone(), connection);
            tokio::spawn(worker(
                config,
                workspace.to_owned(),
                root.map(Path::to_owned),
                client,
                cancel,
                catalog_tx,
                status_tx,
                ready_tx,
            ));
            ready_rx
                .await
                .context("MCP connection worker stopped")?
                .with_context(|| format!("MCP server {name}: connection failed"))?;
        }
        Ok(manager)
    }
    pub(crate) fn notifications(&self) -> broadcast::Receiver<Notification> {
        self.events.subscribe()
    }
    pub(crate) fn statuses(&self) -> BTreeMap<String, Status> {
        self.connections
            .iter()
            .map(|(name, c)| {
                (
                    name.clone(),
                    if c.rejected {
                        Status::Stale
                    } else {
                        c.status.borrow().clone()
                    },
                )
            })
            .collect()
    }
    pub(crate) fn initial_tools(&mut self) -> Catalog {
        self.connections
            .values_mut()
            .flat_map(|c| c.catalog.borrow_and_update().clone().unwrap_or_default())
            .collect()
    }
    pub(crate) fn apply_updates(
        &mut self,
        registry: &mut crate::registry::ToolRegistry,
    ) -> Result<()> {
        let mut failed = false;
        for (name, c) in &mut self.connections {
            if c.catalog.has_changed().unwrap_or(false) {
                let tools = c.catalog.borrow_and_update().clone().unwrap_or_default();
                c.rejected = registry.replace_mcp_server(name, tools).is_err();
                failed |= c.rejected;
            }
        }
        ensure!(
            !failed,
            "MCP catalog refresh rejected; retaining last-known-good tools"
        );
        Ok(())
    }
}

// Dropping any future that owns a live service must stop it, even while setup or
// discovery is pending. Old approved tool snapshots may still retain its Arc.
struct StopService(Arc<RunningService<RoleClient, Client>>);
impl Drop for StopService {
    fn drop(&mut self) {
        self.0.cancellation_token().cancel();
    }
}

#[derive(PartialEq, Eq)]
enum End {
    Cancelled,
    Graceful,
    Disconnected,
    Failed,
}

#[allow(clippy::too_many_arguments)]
async fn worker(
    config: Server,
    workspace: std::path::PathBuf,
    root: Option<std::path::PathBuf>,
    client: Client,
    cancel: CancellationToken,
    catalogs: watch::Sender<Option<Catalog>>,
    status: watch::Sender<Status>,
    ready: oneshot::Sender<Result<()>>,
) {
    let mut ready = Some(ready);
    let mut attempts = 0u32;
    loop {
        let connected = tokio::select! {
            biased;
            _ = cancel.cancelled() => break,
            result = tokio::time::timeout(Duration::from_secs(30), start_with_client(&config, &workspace, root.as_deref(), client.clone())) => {
                result.with_context(|| format!("MCP initialization timed out.{}", transport_hint(&config))).and_then(|r| r).with_context(|| format!("MCP initialization failed.{}", transport_hint(&config)))
            }
        };
        let service = match connected {
            Ok(service) => Arc::new(service),
            Err(error) => {
                if let Some(ready) = ready.take() {
                    let _ = ready.send(Err(error));
                    break;
                }
                // Authentication failures need user intervention, not a retry loop.
                let safe_chain = format!("{error:#}");
                let auth = safe_chain.contains("authorization")
                    || safe_chain.contains("permissions")
                    || safe_chain.contains("401")
                    || safe_chain.contains("403");
                if auth || attempts >= 5 {
                    status.send_replace(Status::Failed);
                    break;
                }
                attempts += 1;
                status.send_replace(Status::Reconnecting);
                tokio::select! { _ = cancel.cancelled() => break, _ = tokio::time::sleep(Duration::from_secs(1 << attempts.min(5))) => {} }
                continue;
            }
        };
        let connected_at = std::time::Instant::now();
        let stop = StopService(service.clone());
        let setup = tokio::select! {
            biased;
            _ = cancel.cancelled() => break,
            result = tokio::time::timeout(Duration::from_secs(30), subscribe(&service, &client, &status)) => result.context("MCP subscription setup timed out").and_then(|r| r),
        };
        let subscription = match setup {
            Ok(subscription) => subscription,
            Err(error) => {
                let diagnostic = format!("{error:#}");
                if ready.is_none()
                    && attempts < 5
                    && (service.is_closed()
                        || diagnostic.contains("timed out")
                        || diagnostic.contains("transport closed"))
                {
                    drop(stop);
                    attempts += 1;
                    status.send_replace(Status::Reconnecting);
                    tokio::select! { _ = cancel.cancelled() => break, _ = tokio::time::sleep(Duration::from_secs(1 << (attempts - 1))) => {} }
                    continue;
                }
                status.send_replace(Status::Failed);
                if let Some(ready) = ready.take() {
                    let _ = ready.send(Err(anyhow::anyhow!("MCP subscription setup failed")));
                }
                break;
            }
        };
        let live_status = status.borrow().clone();
        let mut subscription = subscription;
        // Consume notifications concurrently with discovery; invalidations during
        // pagination remain dirty and force another complete snapshot.
        let outcome = tokio::select! {
            biased;
            _ = cancel.cancelled() => End::Cancelled,
            result = consume(&service, &client, &mut subscription) => result,
            _ = catalog_loop(&service, &client, &catalogs, &status, live_status, &mut ready) => End::Failed,
        };
        if let Some(sub) = subscription.as_mut() {
            let _ = tokio::time::timeout(Duration::from_secs(1), sub.cancel()).await;
        }
        if outcome == End::Graceful {
            // Graceful subscription completion is not connection shutdown. Keep
            // ordinary tools callable, but do not silently reopen the stream.
            status.send_replace(Status::Closed);
            loop {
                tokio::select! {
                    _ = cancel.cancelled() => break,
                    _ = tokio::time::sleep(Duration::from_millis(250)) => {
                        if service.is_closed() { break; }
                    }
                }
            }
            break;
        }
        drop(stop);
        match outcome {
            End::Cancelled | End::Graceful => {
                status.send_replace(Status::Closed);
                break;
            }
            End::Failed => {
                status.send_replace(Status::Failed);
                break;
            }
            End::Disconnected => {
                if let Some(ready) = ready.take() {
                    let _ = ready.send(Err(anyhow::anyhow!(
                        "MCP connection closed during discovery"
                    )));
                    break;
                }
                if connected_at.elapsed() >= Duration::from_secs(60) {
                    attempts = 0;
                }
                attempts += 1;
                if attempts > 5 {
                    status.send_replace(Status::Failed);
                    break;
                }
                status.send_replace(Status::Reconnecting);
                tokio::select! { _ = cancel.cancelled() => break, _ = tokio::time::sleep(Duration::from_secs(1 << (attempts - 1))) => {} }
            }
        }
    }
}

#[allow(deprecated)]
async fn subscribe(
    service: &Arc<RunningService<RoleClient, Client>>,
    client: &Client,
    status: &watch::Sender<Status>,
) -> Result<Option<Subscription>> {
    if service
        .peer_info()
        .is_some_and(|p| p.protocol_version == ProtocolVersion::V_2026_07_28)
    {
        let result = tokio::time::timeout(
            Duration::from_secs(10),
            service.listen(client.filter.clone()),
        )
        .await
        .context("MCP subscription acknowledgment timed out")?;
        match result {
            Ok(sub) => {
                status.send_replace(Status::Live {
                    acknowledged: sub.acknowledged().clone(),
                });
                client.event("notifications/subscriptions/acknowledged", serde_json::json!({"notifications":sub.acknowledged(), "_meta":{"io.modelcontextprotocol/subscriptionId":sub.id()}}));
                Ok(Some(sub))
            }
            Err(rmcp::ServiceError::McpError(error))
                if error.code == ErrorCode::METHOD_NOT_FOUND =>
            {
                status.send_replace(Status::Static);
                Ok(None)
            }
            Err(rmcp::ServiceError::TransportSend(_) | rmcp::ServiceError::TransportClosed) => {
                anyhow::bail!("MCP subscription transport closed")
            }
            Err(_) => anyhow::bail!("MCP subscription rejected"),
        }
    } else {
        // Legacy resource subscriptions are explicit RPCs. Ordinary list changes
        // are delivered via ClientHandler on the legacy notification channel.
        let mut accepted = SubscriptionFilter::new();
        if let Some(info) = service.peer_info() {
            accepted.tools_list_changed = client.filter.tools_list_changed.filter(|requested| {
                *requested
                    && info
                        .capabilities
                        .tools
                        .as_ref()
                        .is_some_and(|c| c.list_changed == Some(true))
            });
            accepted.prompts_list_changed =
                client.filter.prompts_list_changed.filter(|requested| {
                    *requested
                        && info
                            .capabilities
                            .prompts
                            .as_ref()
                            .is_some_and(|c| c.list_changed == Some(true))
                });
            accepted.resources_list_changed =
                client.filter.resources_list_changed.filter(|requested| {
                    *requested
                        && info
                            .capabilities
                            .resources
                            .as_ref()
                            .is_some_and(|c| c.list_changed == Some(true))
                });
        }
        if let Some(uris) = &client.filter.resource_subscriptions {
            for uri in uris {
                let result = tokio::time::timeout(
                    Duration::from_secs(10),
                    service.subscribe(SubscribeRequestParams::new(uri.clone())),
                )
                .await
                .context("MCP resource subscription timed out")?;
                if result.is_ok() {
                    accepted
                        .resource_subscriptions
                        .get_or_insert_with(Vec::new)
                        .push(uri.clone());
                } else {
                    client.event(
                        "habibi/resource_subscription_unavailable",
                        serde_json::json!({"uri": uri}),
                    );
                }
            }
        }
        status.send_replace(Status::Legacy {
            acknowledged: accepted,
        });
        Ok(None)
    }
}

async fn consume(
    service: &Arc<RunningService<RoleClient, Client>>,
    client: &Client,
    subscription: &mut Option<Subscription>,
) -> End {
    loop {
        if let Some(sub) = subscription.as_mut() {
            match sub.next().await {
                Ok(Some(notification)) => {
                    if matches!(
                        notification,
                        ServerNotification::ToolListChangedNotification(_)
                    ) {
                        client.dirty.send_modify(|n| *n = n.wrapping_add(1));
                    }
                    if let Ok(value) = serde_json::to_value(notification)
                        && let Some(method) = value["method"].as_str()
                    {
                        client.event(method, &value["params"]);
                    }
                }
                Ok(None) => {
                    return if matches!(sub.end(), Some(SubscriptionEnd::Abrupt)) {
                        End::Disconnected
                    } else {
                        End::Graceful
                    };
                }
                Err(
                    rmcp::ServiceError::TransportSend(_)
                    | rmcp::ServiceError::TransportClosed
                    | rmcp::ServiceError::SubscriptionLagged { .. },
                ) => {
                    return End::Disconnected;
                }
                Err(_) => return End::Failed,
            }
        } else {
            tokio::time::sleep(Duration::from_millis(250)).await;
            if service.is_closed() {
                return End::Disconnected;
            }
        }
    }
}

async fn catalog_loop(
    service: &Arc<RunningService<RoleClient, Client>>,
    client: &Client,
    catalogs: &watch::Sender<Option<Catalog>>,
    status: &watch::Sender<Status>,
    live_status: Status,
    ready: &mut Option<oneshot::Sender<Result<()>>>,
) {
    let mut dirty = client.dirty.subscribe();
    loop {
        dirty.borrow_and_update();
        match discover_tools(&client.name, service).await {
            Ok(tools) => {
                catalogs.send_replace(Some(tools));
                status.send_replace(live_status.clone());
                if let Some(ready) = ready.take() {
                    let _ = ready.send(Ok(()));
                }
            }
            Err(error) => {
                status.send_replace(Status::Stale);
                if let Some(ready) = ready.take() {
                    let _ = ready.send(Err(error));
                    return;
                }
                // Last-known-good remains installed. Do not echo remote schemas.
                client.event("habibi/catalog_stale", serde_json::json!({}));
            }
        }
        if dirty.changed().await.is_err() {
            return;
        }
        // Coalesce storms, bound discovery rate, and never reset the deadline on
        // each notification (which would allow a server to starve refresh).
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn oversized_notification_payloads_are_not_retained() {
        let client = Client::default();
        let mut receiver = client.events.subscribe();
        client.event("notifications/message", "x".repeat(64 * 1024));
        assert!(receiver.try_recv().is_err());
        client.event("notifications/message", "small");
        assert_eq!(receiver.try_recv().unwrap().params, "small");
    }
}
