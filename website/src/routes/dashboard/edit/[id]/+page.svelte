<script lang="ts">
	import { onMount, setContext } from 'svelte';
	import { type Node, type Edge, SvelteFlowProvider } from '@xyflow/svelte';
	import '@xyflow/svelte/dist/style.css';
	import { api } from '$lib/api/client';
	import { page } from '$app/state';
	import Loader from '@lucide/svelte/icons/loader';
	import Save from '@lucide/svelte/icons/save';
	import ChevronLeft from '@lucide/svelte/icons/chevron-left';
	import Rocket from '@lucide/svelte/icons/rocket';
	import LayoutDashboard from '@lucide/svelte/icons/layout-dashboard';
	import Undo2 from '@lucide/svelte/icons/undo-2';
	import Redo2 from '@lucide/svelte/icons/redo-2';
	import { Button } from '$lib/components/ui/button';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { toast } from 'svelte-sonner';
	import { getLayoutedElements } from '$lib/utils/layout';
	import { decorateEdge, toSourceHandle } from '$lib/utils/edges';
	import { HistoryManager } from '$lib/utils/history.svelte';
	import AIAgentChat from '$lib/components/editor/AIAgentChat.svelte';
	import ConfigPanel from '$lib/components/editor/ConfigPanel.svelte';
	import Sidebar from '$lib/components/editor/Sidebar.svelte';
	import FlowCanvas from '$lib/components/editor/FlowCanvas.svelte';
	import type { components } from '$lib/types/schema';

	type Graph = { nodes: Node[]; edges: Edge[] };

	const history = new HistoryManager<Graph>();

	// Node components read this to light up on live run events (matches the
	// workflow id the backend emits). 'new' never matches, so drafts stay dark.
	setContext('workflowId', () => page.params.id ?? '');

	type WorkflowDef = components['schemas']['WorkflowSchema'];

	type Workflow = {
		id: string;
		deployment_id: string;
		is_active: boolean;
		name: string;
		description: string;
		// Dynamic, catalog-driven workflow JSON (nested execution_config or legacy flat shape); validated server-side.
		// eslint-disable-next-line @typescript-eslint/no-explicit-any
		config: any;
		ui_metadata?: Graph | null;
		webhook_secret?: string | null;
	};

	let isLoading = $state(true);

	let workflow = $state<Workflow | null>(null);
	let nodes = $state<Node[]>([]);
	let edges = $state<Edge[]>([]);
	let selectedNode = $state<Node | null>(null);

	// eslint-disable-next-line @typescript-eslint/no-explicit-any -- dynamic, catalog-driven workflow JSON; validated server-side.
	function syncFlowState(config: any, uiMetadata?: any) {
		if (!config) return;

		// Support both nested execution_config (new schema) and flat config (legacy/DB column)
		const execConfig = config.execution_config || config;
		const nodesMap = execConfig.nodes;
		const edgesList = execConfig.edges || [];

		if (!nodesMap) return;

		let newNodes: Node[] = [];
		let newEdges: Edge[] = [];

		if (uiMetadata && uiMetadata.nodes && uiMetadata.nodes.length > 0) {
			// Restore from UI metadata (positions preserved)
			// eslint-disable-next-line @typescript-eslint/no-explicit-any -- dynamic, catalog-driven workflow JSON; validated server-side.
			newNodes = uiMetadata.nodes.map((uiNode: any) => {
				const backendNode = nodesMap[uiNode.id];
				return {
					...uiNode,
					type: backendNode?.type || uiNode.type,
					data: backendNode ? backendNode.config : uiNode.data
				};
			});
			newEdges = (uiMetadata.edges || []).map(decorateEdge);
		} else {
			// Generate from scratch from the backend nodes map
			// eslint-disable-next-line @typescript-eslint/no-explicit-any -- dynamic, catalog-driven workflow JSON; validated server-side.
			newNodes = Object.entries(nodesMap).map(([id, node]: [string, any]) => ({
				id,
				type: node.type,
				data: node.config,
				position: { x: 0, y: 0 }
			}));

			// eslint-disable-next-line @typescript-eslint/no-explicit-any -- dynamic, catalog-driven workflow JSON; validated server-side.
			newEdges = edgesList.map((edge: any, index: number) =>
				decorateEdge({
					id: edge.id || `e-${index}`,
					source: edge.source,
					target: edge.target,
					sourceHandle: edge.sourceHandle || null,
					targetHandle: edge.targetHandle || null,
					animated: true
				})
			);
		}

		nodes = newNodes;
		edges = newEdges;

		// If no UI metadata, automatically apply layout. A workflow created from a
		// template or a position-less import stores `{}`, which is truthy — check
		// for actual saved nodes, or everything stacks at (0,0).
		if (!uiMetadata?.nodes?.length && nodes.length > 0) {
			setTimeout(() => onLayout('LR'), 50);
		}
	}

	async function loadWorkflow() {
		const id = page.params.id;
		const source = page.url.searchParams.get('source');

		if (id === 'new') {
			if (source === 'ai') {
				const blueprint = sessionStorage.getItem('ai_blueprint');
				if (blueprint) {
					const data: WorkflowDef = JSON.parse(blueprint);
					workflow = {
						id: 'new',
						deployment_id: '',
						is_active: data.is_active ?? false,
						name: data.name || 'AI Generated Agent',
						description: data.description || '',
						config: data,
						ui_metadata: null
					} as Workflow;

					syncFlowState(data);
					isLoading = false;
					return;
				}
			}

			const config: WorkflowDef = {
				name: 'New Custom Agent',
				description: 'Automate tasks with custom logic.',
				is_active: true,
				execution_config: {
					nodes: {
						trigger: {
							id: 'trigger',
							type: 'trigger',
							config: {
								type: 'manual',
								config: { description: 'Triggered manually via the UI' }
							}
						}
					},
					edges: [],
					start_node_ids: ['trigger']
				},
				ui_metadata: null
			};

			workflow = {
				id: 'new',
				deployment_id: '',
				is_active: config.is_active,
				name: config.name,
				description: config.description,
				config: config,
				ui_metadata: null
			} as Workflow;

			syncFlowState(config);
			setTimeout(takeSnapshot, 100);
			isLoading = false;
			return;
		}

		try {
			const res = await api.get<Workflow>(`/api/workflow/get_workflow/${id}`);
			workflow = res;

			if (workflow) {
				syncFlowState(workflow.config, workflow.ui_metadata);
				// Starting point for undo.
				setTimeout(takeSnapshot, 100);
			}
		} catch (err) {
			toast.error('Failed to load workflow.');
			console.error('Failed to load workflow:', err);
		} finally {
			isLoading = false;
		}
	}

	function onLayout(direction = 'LR') {
		const layouted = getLayoutedElements(nodes, edges, direction);
		nodes = [...layouted.nodes];
		edges = [...layouted.edges];
		takeSnapshot();
	}

	function onNodeClick({ node }: { event: MouseEvent | TouchEvent; node: Node }) {
		selectedNode = node;
	}

	/** Plain copy of the canvas. */
	function snapshotGraph(): Graph {
		// `unknown` because xyflow's types are too deep for Svelte's Snapshot type to expand.
		return {
			nodes: $state.snapshot<unknown>(nodes) as Node[],
			edges: $state.snapshot<unknown>(edges) as Edge[]
		};
	}

	function getUpdatedConfig(): WorkflowDef | null {
		if (!workflow) return null;

		const { nodes: currentNodes, edges: currentEdges } = snapshotGraph();

		const nodesDict: Record<string, components['schemas']['WorkflowNode']> = {};
		const startNodeIds: string[] = [];

		currentNodes.forEach((node) => {
			nodesDict[node.id] = {
				id: node.id,
				type: node.type as 'trigger' | 'action' | 'condition',
				config: node.data as unknown as components['schemas']['WorkflowNode']['config']
			};

			if (node.type === 'trigger') {
				startNodeIds.push(node.id);
			}
		});

		if (startNodeIds.length === 0) {
			toast.error('Workflow must have at least one trigger!');
			return null;
		}

		return {
			name: workflow.name,
			description: workflow.description,
			is_active: workflow.is_active,
			execution_config: {
				nodes: nodesDict,
				edges: currentEdges.map((e) => ({
					id: e.id,
					source: e.source,
					target: e.target,
					sourceHandle: toSourceHandle(e.sourceHandle),
					targetHandle: e.targetHandle
				})),
				start_node_ids: startNodeIds
			},
			ui_metadata: {
				nodes: currentNodes,
				edges: currentEdges
			}
		};
	}

	async function handleSave() {
		const config = getUpdatedConfig();
		if (!config || !workflow) return;

		try {
			isLoading = true;

			if (workflow.id === 'new') {
				const res = await api.post<{ id: string; webhook_secret?: string | null }>(
					`/api/workflow/create`,
					config
				);

				sessionStorage.removeItem('ai_blueprint');

				workflow.id = res.id;
				workflow.webhook_secret = res.webhook_secret ?? null;
				toast.success('Workflow deployed successfully!');
				goto(resolve(`/dashboard/edit/${res.id}`));
			} else {
				await api.patch(`/api/workflow/update-config`, {
					deployment_id: workflow.id,
					schema: config
				});
				toast.success('Workflow saved successfully!');
			}
		} catch (e) {
			let message = 'Failed to save the workflow.';
			const err = e as { detail?: { msg: string }[]; message?: string };

			if (err.detail && Array.isArray(err.detail) && err.detail.length > 0) {
				message = err.detail[0].msg;
				// Pydantic/FastAPI often prefix ValueError messages with 'Value error, '
				if (message.startsWith('Value error, ')) {
					message = message.replace('Value error, ', '');
				}
			} else if (err.message) {
				message = err.message;
			}

			toast.error(message);
			console.error('Save error:', e);
		} finally {
			isLoading = false;
		}
	}

	function takeSnapshot() {
		history.push(snapshotGraph());
	}

	function handleUndo() {
		const previous = history.undo({ nodes, edges });
		if (previous) {
			nodes = previous.nodes;
			edges = previous.edges;
		}
	}

	function handleRedo() {
		const next = history.redo();
		if (next) {
			nodes = next.nodes;
			edges = next.edges;
		}
	}

	function handleKeyDown(e: KeyboardEvent) {
		if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
			e.preventDefault();
			if (e.shiftKey) handleRedo();
			else handleUndo();
		}
		if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
			e.preventDefault();
			handleRedo();
		}
		if ((e.key === 'Delete' || e.key === 'Backspace') && selectedNode) {
			if (
				document.activeElement?.tagName !== 'INPUT' &&
				document.activeElement?.tagName !== 'TEXTAREA'
			) {
				e.preventDefault();
				deleteSelectedNode();
			}
		}
	}

	function deleteSelectedNode() {
		if (!selectedNode) return;
		takeSnapshot();
		const nodeId = selectedNode.id;
		nodes = nodes.filter((n) => n.id !== nodeId);
		edges = edges.filter((e) => e.source !== nodeId && e.target !== nodeId);
		selectedNode = null;
		takeSnapshot();
	}

	function handleAIUpdate(newConfig: WorkflowDef) {
		// Sync the new backend schema to your SvelteFlow nodes/edges
		syncFlowState(newConfig, newConfig.ui_metadata);

		// Auto-layout the graph because the AI doesn't output X/Y coordinates
		setTimeout(() => {
			onLayout('LR');
			// Take a snapshot so the user can Undo the AI's changes if they don't like them
			takeSnapshot();
			toast.success('Workflow updated by AI');
		}, 100);
	}

	onMount(loadWorkflow);
</script>

<svelte:window onkeydown={handleKeyDown} />

<div class="flex overflow-hidden bg-background" style="height: 96vh;">
	{#if workflow}
		<Sidebar />

		<div class="flex grow flex-col">
			<header class="flex items-center justify-between border-b bg-card p-4">
				<div class="flex items-center gap-2">
					<Button variant="ghost" size="sm" onclick={() => goto(resolve('/dashboard'))}>
						<ChevronLeft class="h-4 w-4" />
					</Button>

					<div class="ml-2 flex items-center gap-1 border-l pl-2">
						<Button
							variant="ghost"
							size="icon"
							class="h-8 w-8"
							onclick={handleUndo}
							disabled={!history.canUndo}
						>
							<Undo2 class="h-4 w-4" />
						</Button>
						<Button
							variant="ghost"
							size="icon"
							class="h-8 w-8"
							onclick={handleRedo}
							disabled={!history.canRedo}
						>
							<Redo2 class="h-4 w-4" />
						</Button>
					</div>
				</div>

				<div class="flex flex-col items-center">
					<input
						type="text"
						bind:value={workflow.name}
						class="rounded bg-transparent px-2 text-center text-lg font-bold outline-none focus:ring-1 focus:ring-primary"
					/>
					<input
						type="text"
						bind:value={workflow.description}
						maxlength="100"
						class="w-full max-w-lg truncate bg-transparent text-center text-xs text-muted-foreground outline-none"
						title={workflow.description}
					/>
				</div>

				<div class="flex items-center gap-2">
					<Button
						variant="ghost"
						size="sm"
						class="gap-2"
						onclick={() => onLayout('LR')}
						disabled={isLoading}
					>
						<LayoutDashboard class="h-4 w-4" /> Layout
					</Button>

					{#if workflow.id === 'new'}
						<Button
							onclick={handleSave}
							size="sm"
							class="gap-2"
							variant="default"
							disabled={isLoading}
						>
							{#if isLoading}<Loader class="animate-spin" size={16} />{/if}
							<Rocket class="h-4 w-4" /> Deploy
						</Button>
					{:else}
						<Button
							onclick={handleSave}
							size="sm"
							class="gap-2"
							variant="outline"
							disabled={isLoading}
						>
							{#if isLoading}<Loader class="animate-spin" size={16} />{/if}
							<Save class="h-4 w-4" /> Save
						</Button>
					{/if}
				</div>
			</header>

			<main class="relative grow">
				<SvelteFlowProvider>
					<FlowCanvas bind:nodes bind:edges {onNodeClick} {takeSnapshot} />
				</SvelteFlowProvider>

				<AIAgentChat onAIUpdate={handleAIUpdate} getCurrentConfig={getUpdatedConfig} />
			</main>
		</div>

		{#if selectedNode}
			<ConfigPanel
				bind:node={selectedNode}
				{nodes}
				workflowId={workflow?.id ?? null}
				webhookSecret={workflow?.webhook_secret ?? null}
				onClose={() => (selectedNode = null)}
				onDelete={deleteSelectedNode}
			/>
		{/if}
	{:else if isLoading}
		<div class="flex h-full w-full items-center justify-center">
			<Loader class="animate-spin text-primary" size={48} />
		</div>
	{/if}
</div>
