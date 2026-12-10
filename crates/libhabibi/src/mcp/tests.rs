use super::*;
use crate::{Provider, SessionConfig, auth::AuthStore};
use serde_json::json;
use tokio::io::{AsyncBufReadExt, BufReader};

const SCRIPT: &str = include_str!("fixture.py");

struct Fixture {
    session: Session,
    control: Option<Arc<dyn crate::Tool>>,
    _child: Option<tokio::process::Child>,
    _dir: tempfile::TempDir,
}
impl Fixture {
    async fn new(transport: &str, mode: &str, filter: Option<SubscriptionFilter>) -> Result<Self> {
        let dir = tempfile::tempdir()?;
        let mut config = SessionConfig::new(Provider::Ollama, dir.path());
        config.discover_skills = false;
        let mut session = Session::new(config, AuthStore::new(dir.path().join("auth")))?;
        let mut child = None;
        let marker = dir.path().join("generation").to_string_lossy().into_owned();
        let server = if transport == "stdio" {
            Server::Stdio(StdioServer {
                disabled: false,
                command: "python3".into(),
                args: vec![
                    "-u".into(),
                    "-c".into(),
                    SCRIPT.into(),
                    transport.into(),
                    mode.into(),
                    marker.clone(),
                ],
                env_from: BTreeMap::new(),
            })
        } else {
            let mut process = tokio::process::Command::new("python3")
                .args(["-u", "-c", SCRIPT, transport, mode, &marker])
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::inherit())
                .kill_on_drop(true)
                .spawn()?;
            let mut line = String::new();
            BufReader::new(process.stdout.take().unwrap())
                .read_line(&mut line)
                .await?;
            let port: u16 = line.trim().parse()?;
            child = Some(process);
            Server::Http(HttpServer {
                disabled: false,
                url: format!("http://127.0.0.1:{port}/mcp"),
                bearer_token_env: None,
            })
        };
        let filters = filter
            .map(|f| BTreeMap::from([("fixture".into(), f)]))
            .unwrap_or_default();
        let mut manager = tokio::time::timeout(
            Duration::from_secs(5),
            live::Manager::connect(
                Config {
                    servers: BTreeMap::from([("fixture".into(), server)]),
                    subscriptions: BTreeMap::new(),
                },
                dir.path(),
                None,
                filters,
            ),
        )
        .await??;
        let control = manager
            .initial_tools()
            .into_iter()
            .find(|t| t.definition().name == "mcp__fixture__control");
        session.install_mcp(manager)?;
        Ok(Self {
            session,
            control,
            _child: child,
            _dir: dir,
        })
    }
    async fn command(&self, args: Value) -> Result<ToolOutput> {
        self.control
            .as_ref()
            .unwrap()
            .execute(
                args,
                ToolContext {
                    workspace: self._dir.path(),
                    cancel: tokio_util::sync::CancellationToken::new(),
                },
            )
            .await
    }
    fn names(&self) -> Vec<String> {
        self.session
            .tool_definitions()
            .iter()
            .filter(|d| d.name.starts_with("mcp__"))
            .map(|d| d.name.clone())
            .collect()
    }
    async fn wait(&mut self, check: impl Fn(&Self) -> bool) {
        tokio::time::timeout(Duration::from_secs(5), async {
            loop {
                let _ = self.session.refresh_mcp();
                if check(self) {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .expect("fixture state did not converge");
    }
}

#[tokio::test]
async fn modern_stdio_and_http_refresh_add_change_remove_atomically() {
    for transport in ["stdio", "http"] {
        let mut f = Fixture::new(transport, "normal", None).await.unwrap();
        assert!(matches!(
            f.session.mcp_statuses()["fixture"],
            Status::Live { .. }
        ));
        assert!(f.names().contains(&"mcp__fixture__old".into()));
        f.command(json!({"state":1})).await.unwrap();
        // Receipt alone never mutates the registry during an approval window.
        tokio::time::sleep(Duration::from_millis(400)).await;
        assert!(f.names().contains(&"mcp__fixture__old".into()));
        f.wait(|f| f.names().contains(&"mcp__fixture__new".into()))
            .await;
        assert!(!f.names().contains(&"mcp__fixture__old".into()));
        f.command(json!({"state":2})).await.unwrap();
        f.wait(|f| {
            f.session.tool_definitions().iter().any(|d| {
                d.name == "mcp__fixture__new" && d.schema["properties"]["value"]["type"] == "string"
            })
        })
        .await;
        f.command(json!({"state":3})).await.unwrap();
        f.wait(|f| f.names() == ["mcp__fixture__control"]).await;
        f.session.disconnect_mcp();
        assert!(!f.session.mcp_connected());
        assert!(f.names().is_empty());
    }
}

#[tokio::test]
async fn legacy_stdio_notifications_refresh_catalog() {
    let mut f = Fixture::new("stdio", "legacy", None).await.unwrap();
    assert_eq!(
        f.session.mcp_statuses()["fixture"],
        Status::Legacy {
            acknowledged: SubscriptionFilter::builder().tools_list_changed().build()
        }
    );
    f.command(json!({"state":1})).await.unwrap();
    f.wait(|f| f.names().contains(&"mcp__fixture__new".into()))
        .await;
}

#[tokio::test]
async fn zero_tool_servers_remain_connected_and_receive_changes() {
    for transport in ["stdio", "http"] {
        let mut f = Fixture::new(transport, "empty", None).await.unwrap();
        assert!(f.session.mcp_connected());
        f.wait(|f| f.names().contains(&"mcp__fixture__new".into()))
            .await;
    }
}

#[tokio::test]
async fn invalid_refresh_keeps_last_good_catalog_and_can_recover() {
    let mut f = Fixture::new("stdio", "normal", None).await.unwrap();
    for state in [4, 5, 6] {
        f.command(json!({"state":state})).await.unwrap();
        f.wait(|f| f.session.mcp_statuses()["fixture"] == Status::Stale)
            .await;
        assert!(f.names().contains(&"mcp__fixture__old".into()));
        f.command(json!({"state":0})).await.unwrap();
        f.wait(|f| matches!(f.session.mcp_statuses()["fixture"], Status::Live { .. }))
            .await;
    }
}

#[tokio::test]
async fn all_filters_deliver_host_events_without_conversation_input() {
    for transport in ["stdio", "http"] {
        let filter = SubscriptionFilter::builder()
            .tools_list_changed()
            .prompts_list_changed()
            .resources_list_changed()
            .resource_subscription("file:///fixture")
            .build();
        let f = Fixture::new(transport, "normal", Some(filter.clone()))
            .await
            .unwrap();
        assert_eq!(
            f.session.mcp_statuses()["fixture"],
            Status::Live {
                acknowledged: filter
            }
        );
        let mut events = f.session.mcp_notifications().unwrap();
        f.command(json!({"command":"events"})).await.unwrap();
        let mut methods = Vec::new();
        for _ in 0..3 {
            let event = tokio::time::timeout(Duration::from_secs(2), events.recv())
                .await
                .unwrap()
                .unwrap();
            assert_eq!(event.server, "fixture");
            assert!(event.params["_meta"]["io.modelcontextprotocol/subscriptionId"].is_number());
            methods.push(event.method);
        }
        assert_eq!(
            methods,
            [
                "notifications/prompts/list_changed",
                "notifications/resources/list_changed",
                "notifications/resources/updated"
            ]
        );
    }
}

#[tokio::test]
async fn acknowledgment_subset_and_unsupported_method_are_nonfatal() {
    for transport in ["stdio", "http"] {
        for mode in ["partial", "unsupported"] {
            let f = Fixture::new(transport, mode, None).await.unwrap();
            assert!(f.names().contains(&"mcp__fixture__control".into()));
            if mode == "partial" {
                assert_eq!(
                    f.session.mcp_statuses()["fixture"],
                    Status::Live {
                        acknowledged: SubscriptionFilter::new()
                    }
                );
            } else {
                assert_eq!(f.session.mcp_statuses()["fixture"], Status::Static);
            }
        }
    }
}

#[tokio::test]
async fn invalid_ack_and_notification_before_ack_are_rejected() {
    for transport in ["stdio", "http"] {
        for mode in ["badack", "beforeack"] {
            assert!(
                Fixture::new(transport, mode, None).await.is_err(),
                "{transport} {mode}"
            );
        }
    }
}

#[tokio::test]
async fn graceful_completion_is_not_reconnected() {
    for transport in ["stdio", "http"] {
        let mut f = Fixture::new(transport, "normal", None).await.unwrap();
        // The original call can race with connection shutdown; no retry is allowed.
        let _ = f.command(json!({"command":"close"})).await;
        f.wait(|f| f.session.mcp_statuses()["fixture"] == Status::Closed)
            .await;
        tokio::time::sleep(Duration::from_millis(300)).await;
        assert_eq!(f.session.mcp_statuses()["fixture"], Status::Closed);
        assert!(f.command(json!({"command":"stats"})).await.is_ok());
    }
}

#[tokio::test]
async fn out_of_filter_notifications_fail_closed() {
    for transport in ["stdio", "http"] {
        let mut f = Fixture::new(transport, "normal", None).await.unwrap();
        let _ = f.command(json!({"command":"unrequested"})).await;
        f.wait(|f| f.session.mcp_statuses()["fixture"] == Status::Failed)
            .await;
    }
}

#[tokio::test]
async fn event_bus_reports_lag_instead_of_growing_without_bound() {
    // Test through the full public bounded receiver instead of making events model messages.
    let f = Fixture::new("stdio", "normal", None).await.unwrap();
    let mut events = f.session.mcp_notifications().unwrap();
    f.command(json!({"command":"storm"})).await.unwrap();
    tokio::time::timeout(Duration::from_secs(5), async {
        // Do not drain the receiver: wait until the 64-slot bus has overflowed.
        // A fixed sleep races notification delivery on busy CI runners.
        while events.len() <= 64 {
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .expect("notification storm did not overflow the bounded event bus");
    assert!(matches!(
        events.try_recv(),
        Err(tokio::sync::broadcast::error::TryRecvError::Lagged(_))
    ));
}

#[tokio::test]
async fn abrupt_disconnect_reconnects_resubscribes_and_refetches() {
    for transport in ["stdio", "http"] {
        let mut f = Fixture::new(transport, "normal", None).await.unwrap();
        let _ = f.command(json!({"command":"drop"})).await;
        f.wait(|f| {
            f.names().contains(&"mcp__fixture__new".into())
                && matches!(f.session.mcp_statuses()["fixture"], Status::Live { .. })
        })
        .await;
        assert!(!f.names().contains(&"mcp__fixture__old".into()));
    }
}

#[tokio::test]
async fn disconnect_cancels_subscription_even_when_tool_snapshot_is_retained() {
    for transport in ["stdio", "http"] {
        let mut f = Fixture::new(transport, "normal", None).await.unwrap();
        f.session.disconnect_mcp();
        tokio::time::timeout(Duration::from_secs(3), async {
            while !f._dir.path().join("generation.closed").exists() {
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .expect("subscription was not cancelled on transport");
        assert!(f.command(json!({"command":"stats"})).await.is_err());
    }
}

#[tokio::test]
async fn unrelated_subscription_id_is_not_delivered_to_host() {
    for transport in ["stdio", "http"] {
        let f = Fixture::new(transport, "normal", None).await.unwrap();
        let mut events = f.session.mcp_notifications().unwrap();
        let _ = f.command(json!({"command":"wrong"})).await;
        tokio::time::sleep(Duration::from_millis(100)).await;
        assert!(events.try_recv().is_err());
    }
}

#[tokio::test]
#[ignore = "125-second HTTP stream lifetime check; run explicitly when changing transport timeouts"]
async fn http_subscription_outlives_ordinary_rpc_deadline_without_reconnect() {
    let mut f = Fixture::new("http", "normal", None).await.unwrap();
    tokio::time::sleep(Duration::from_secs(125)).await;
    assert_eq!(
        std::fs::read_to_string(f._dir.path().join("generation.listens")).unwrap(),
        "1"
    );
    f.command(json!({"state":1})).await.unwrap();
    f.wait(|f| f.names().contains(&"mcp__fixture__new".into()))
        .await;
}

#[tokio::test]
async fn request_scoped_progress_and_logging_reach_host_not_model_messages() {
    for transport in ["stdio", "http"] {
        let f = Fixture::new(transport, "normal", None).await.unwrap();
        let mut events = f.session.mcp_notifications().unwrap();
        f.command(json!({"command":"progress"})).await.unwrap();
        let first = tokio::time::timeout(Duration::from_secs(2), events.recv())
            .await
            .unwrap()
            .unwrap();
        let second = tokio::time::timeout(Duration::from_secs(2), events.recv())
            .await
            .unwrap()
            .unwrap();
        let methods = [first.method.as_str(), second.method.as_str()];
        assert!(methods.contains(&"notifications/progress"));
        assert!(methods.contains(&"notifications/message"));
        assert!(f.session.messages().is_empty());
    }
}

#[tokio::test]
async fn resource_only_servers_do_not_require_tool_capability() {
    for transport in ["stdio", "http"] {
        let filter = SubscriptionFilter::builder()
            .resource_subscription("file:///fixture")
            .build();
        let f = Fixture::new(transport, "resources", Some(filter.clone()))
            .await
            .unwrap();
        assert!(f.names().is_empty());
        assert!(f.session.mcp_connected());
        assert_eq!(
            f.session.mcp_statuses()["fixture"],
            Status::Live {
                acknowledged: filter
            }
        );
    }
}
