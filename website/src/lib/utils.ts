import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import { goto } from '$app/navigation';
import { api } from '$lib/api/client';

export function cn(...inputs: ClassValue[]) {
	return twMerge(clsx(inputs));
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type WithoutChild<T> = T extends { child?: any } ? Omit<T, 'child'> : T;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type WithoutChildren<T> = T extends { children?: any } ? Omit<T, 'children'> : T;
export type WithoutChildrenOrChild<T> = WithoutChildren<WithoutChild<T>>;
export type WithElementRef<T, U extends HTMLElement = HTMLElement> = T & { ref?: U | null };

export function formatLabel(text: string | undefined) {
	if (!text) return '';

	const formatedText = text.replace(/_/g, ' ');
	return formatedText.charAt(0).toUpperCase() + formatedText.slice(1);
}

export async function logout() {
	try {
		await api.post('/api/auth/logout', {});
	} catch {
		// ignore; clear client state regardless
	}
	goto('/login');
}

export function formatDate(dateStr: string | null | undefined) {
	if (!dateStr) return 'N/A';
	const date = new Date(dateStr);
	return date.toLocaleString();
}

export function formatDuration(seconds: number) {
	if (seconds < 60) return `${seconds.toFixed(1)}s`;
	const mins = Math.floor(seconds / 60);
	const secs = (seconds % 60).toFixed(0);
	return `${mins}m ${secs}s`;
}
