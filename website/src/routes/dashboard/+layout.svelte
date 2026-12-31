<script lang="ts">
	import { onMount } from 'svelte';
	import { api, wsUrl } from '$lib/api/client';
	import { toast, Toaster } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { SvelteMap } from 'svelte/reactivity';
	import LayoutDashboard from '@lucide/svelte/icons/layout-dashboard';
	import CirclePlus from '@lucide/svelte/icons/circle-plus';
	import Plug from '@lucide/svelte/icons/plug';
	import LogOut from '@lucide/svelte/icons/log-out';
	import User from '@lucide/svelte/icons/user';
	import History from '@lucide/svelte/icons/history';
	import Settings from '@lucide/svelte/icons/settings';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { workflowStore } from '$lib/store/workflowStore.svelte';
	import { logout } from '$lib/utils';

	let { children } = $props();

	let gmailNeedsReconnect = $state(false);
	let userEmail = $state<string | null>(null);
	let userId = $state<string | null>(null);
	let userInitials = $state('?');
	let socket: WebSocket | null = null;
	let retryTimer: ReturnType<typeof setTimeout> | null = null;
	// Set on teardown so a closing socket doesn't schedule a reconnect for a
	// component that no longer exists.
	let disposed = false;

	const RETRY_MIN_MS = 5_000;
	const RETRY_MAX_MS = 60_000;
	let retryDelay = RETRY_MIN_MS;

	type IntegrationStatus = {
		provider: string;
		is_connected: boolean;
		email: string | null;
		needs_reconnect: boolean;
	};

	type ConnectionStatusResponse = {
		integrations: IntegrationStatus[];
	};

	async function loadUser() {
		try {
			const me = await api.get<{ id: string; email: string }>('/api/auth/me');
			userEmail = me.email;
			userInitials = me.email.slice(0, 2).toUpperCase();
			userId = me.id;
		} catch (err) {
			console.error('Failed to load user', err);
		}
	}

	function triggerReconnectAlert() {
		gmailNeedsReconnect = true;

		toast.error('Gmail connection expired', {
			description: 'Please re-connect to keep your agents running.',
			duration: Number.POSITIVE_INFINITY,
			action: {
				label: 'Re-Connect',
				onClick: () => {
					toast.dismiss();
					goto(resolve('/dashboard/integrations'));
				}
			}
		});
	}

	async function checkAndRecoverConnections() {
		try {
			const res = await api.get<ConnectionStatusResponse>('/api/connection/status');
			const google = res.integrations.find((i) => i.provider === 'google');

			if (google && google.is_connected) {
				if (google.needs_reconnect) {
					triggerReconnectAlert();
					return;
				}

				try {
					await api.get('/api/webhooks/listen-to-gmail');

					console.log('Gmail webhook silently verified/renewed.');
					gmailNeedsReconnect = false;
				} catch (err) {
					console.error('Silent webhook renewal failed', err);
					triggerReconnectAlert();
				}
			}
		} catch (err) {
			console.error('Failed to fetch connection status', err);
		}
	}

	type WorkflowRun = {
		id: string;
		name: string;
		state_name: string;
		deployment_name?: string;
		deployment_id?: string;
	};

	let knownRunStates = new SvelteMap<string, string>();

	function scheduleReconnect() {
		if (disposed) return;
		console.log(`Workflow WebSocket unavailable. Retrying in ${retryDelay / 1000}s...`);
		retryTimer = setTimeout(initWorkflowWebSocket, retryDelay);
		retryDelay = Math.min(retryDelay * 2, RETRY_MAX_MS);
	}

	async function initWorkflowWebSocket() {
		// Auth comes from the HttpOnly access_token cookie sent on the WS handshake.
		// A handshake can't refresh an expired cookie, but this API call does.
		await loadUser();

		// The component may have been torn down while the request was running.
		if (disposed) return;
		if (!userId) {
			scheduleReconnect();
			return;
		}

		socket = new WebSocket(wsUrl(`/api/workflow/ws/workflows/${userId}`));

		socket.onopen = () => {
			retryDelay = RETRY_MIN_MS;
		};

		socket.onmessage = (event) => {
			const message = JSON.parse(event.data);
			if (message.type === 'workflow_update') {
				const latestRuns: WorkflowRun[] = message.data;

				workflowStore.setLatestRuns(latestRuns);

				for (const run of latestRuns) {
					const lastState = knownRunStates.get(run.id);

					if (lastState && lastState !== 'Failed' && run.state_name === 'Failed') {
						toast.error(`Agent Run Failed: ${run.name}`, {
							description: 'The execution encountered an error.',
							action: {
								label: 'View Logs',
								onClick: () => {
									const targetId = run.deployment_id || '';
									goto(resolve(`/dashboard/agent/${targetId}/history?runId=${run.id}`));
								}
							}
						});
					}

					knownRunStates.set(run.id, run.state_name);
				}
			} else if (message.type === 'node_started') {
				workflowStore.setNodeStatus(message.workflow_id, message.node_id, 'running');
				toast.info(`Step running: ${message.node_id}`);
			} else if (message.type === 'node_completed') {
				workflowStore.setNodeStatus(message.workflow_id, message.node_id, 'completed');
				toast.success(`Step done: ${message.node_id}`);
			} else if (message.type === 'flow_finished') {
				// Let the final node states linger briefly, then reset the canvas.
				if (message.workflow_id) {
					setTimeout(() => workflowStore.clearRun(message.workflow_id), 2500);
				}
				if (message.status === 'success') {
					toast.success('Workflow finished');
				} else if (message.status === 'partial') {
					toast.warning('Workflow finished with some failed steps');
				} else {
					toast.error('Workflow failed');
				}
			} else if (message.type === 'node_failed' && message.handled) {
				// The user modelled this failure with an error path — it routed to a
				// handler and the run continues, so it is a warning, not an incident.
				workflowStore.setNodeStatus(message.workflow_id, message.node_id, 'failed');
				toast.warning(`Step Failed (handled): ${message.node_id}`, {
					description: message.error || 'Routed to the error handler.'
				});
			} else if (message.type === 'node_failed') {
				workflowStore.setNodeStatus(message.workflow_id, message.node_id, 'failed');
				toast.error(`Step Failed: ${message.node_id}`, {
					description: message.error || 'A workflow step encountered an error.',
					action: {
						label: 'View Logs',
						onClick: () => {
							goto(
								resolve(`/dashboard/agent/${message.workflow_id}/history?runId=${message.run_id}`)
							);
						}
					}
				});
			} else if (message.type === 'notification') {
				console.log('Message  was sent from back to front.');
				toast.success(message.message);
			}
		};

		socket.onclose = scheduleReconnect;

		socket.onerror = (err) => {
			console.error('Workflow WebSocket error:', err);
		};
	}

	onMount(() => {
		initWorkflowWebSocket();
		checkAndRecoverConnections();

		const connInterval = setInterval(checkAndRecoverConnections, 1000 * 60 * 45);

		return () => {
			// Order matters: disposed must be set before close() fires onclose,
			// otherwise onclose schedules a reconnect for the torn-down component.
			disposed = true;
			clearInterval(connInterval);
			if (retryTimer) clearTimeout(retryTimer);
			if (socket) socket.close();
		};
	});
</script>

<div class="flex min-h-screen flex-col">
	<header
		class="sticky top-0 z-10 border-b bg-background/95 backdrop-blur supports-backdrop-filter:bg-background/60"
	>
		<nav class="flex h-14 items-center gap-6 px-6">
			<a
				href={resolve('/dashboard')}
				class="flex items-center gap-2 text-sm font-medium transition-colors {page.url.pathname ===
				'/dashboard'
					? 'text-foreground'
					: 'text-muted-foreground hover:text-foreground'}"
			>
				<LayoutDashboard class="h-4 w-4" />
				Agents
			</a>

			<a
				href={resolve('/dashboard/new')}
				class="flex items-center gap-2 text-sm font-medium transition-colors {page.url.pathname ===
				'/dashboard/new'
					? 'text-foreground'
					: 'text-muted-foreground hover:text-foreground'}"
			>
				<CirclePlus class="h-4 w-4" />
				New Agent
			</a>

			<a
				href={resolve('/dashboard/integrations')}
				class="flex items-center gap-2 text-sm font-medium transition-colors {page.url.pathname ===
				'/dashboard/integrations'
					? 'text-foreground'
					: 'text-muted-foreground hover:text-foreground'}"
			>
				<Plug class="h-4 w-4" />
				Integrations
			</a>

			<a
				href={resolve('/dashboard/history')}
				class="flex items-center gap-2 text-sm font-medium transition-colors {page.url.pathname ===
				'/dashboard/history'
					? 'text-foreground'
					: 'text-muted-foreground hover:text-foreground'}"
			>
				<History class="h-4 w-4" />
				History
			</a>

			<a
				href={resolve('/dashboard/settings')}
				class="flex items-center gap-2 text-sm font-medium transition-colors {page.url.pathname ===
				'/dashboard/settings'
					? 'text-foreground'
					: 'text-muted-foreground hover:text-foreground'}"
			>
				<Settings class="h-4 w-4" />
				Settings
			</a>

			<div class="ml-auto">
				<DropdownMenu.Root>
					<DropdownMenu.Trigger asChild>
						<button
							class="flex h-8 w-8 items-center justify-center rounded-full bg-primary text-xs font-bold text-primary-foreground transition-opacity hover:opacity-80"
							title={userEmail ?? 'Profile'}
						>
							{#if userEmail}
								{userInitials}
							{:else}
								<User class="h-4 w-4" />
							{/if}
						</button>
					</DropdownMenu.Trigger>

					<DropdownMenu.Content align="end" class="w-56">
						<DropdownMenu.Label>
							<p class="text-xs text-muted-foreground">Signed in as</p>
							<p class="truncate text-sm font-medium">{userEmail ?? '...'}</p>
						</DropdownMenu.Label>
						<DropdownMenu.Separator />
						<DropdownMenu.Item
							class="cursor-pointer text-destructive focus:text-destructive"
							onclick={logout}
						>
							<LogOut class="mr-2 h-4 w-4" />
							Log out
						</DropdownMenu.Item>
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			</div>
		</nav>
	</header>

	{#if gmailNeedsReconnect}
		<div
			class="flex items-center justify-between bg-destructive/15 px-6 py-3 text-sm font-medium text-destructive"
		>
			<p>⚠️ Your Gmail connection requires authorization to continue processing automations.</p>
			<button
				class="text-destructive-foreground rounded-md bg-destructive px-3 py-1.5 transition-colors hover:bg-destructive/90"
				onclick={() => goto(resolve('/dashboard/integrations'))}
			>
				Fix Connection
			</button>
		</div>
	{/if}

	<main class="flex-1 overflow-auto">
		{@render children()}
	</main>
</div>

<Toaster richColors position="top-right" />
