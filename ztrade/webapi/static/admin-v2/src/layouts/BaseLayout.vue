<script setup lang="ts">
import { RouterView, RouterLink } from 'vue-router'
</script>

<template>
  <div class="flex h-screen w-full bg-background text-foreground overflow-hidden">
    <!-- Sidebar -->
    <aside class="w-64 border-r bg-card flex flex-col hidden md:flex">
      <div class="h-14 border-b flex items-center px-4 font-bold tracking-tight text-lg">
        <span class="text-primary mr-2">Z</span>Trade
      </div>
      
      <nav class="flex-1 overflow-y-auto py-4 px-2 space-y-1">
        <RouterLink 
          to="/dashboard" 
          class="flex items-center px-3 py-2 rounded-md text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
          active-class="bg-accent text-accent-foreground"
        >
          Dashboard
        </RouterLink>
        
        <RouterLink 
          to="/pipeline" 
          class="flex items-center px-3 py-2 rounded-md text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
          active-class="bg-accent text-accent-foreground"
        >
          Pipeline Trace
        </RouterLink>

        <RouterLink 
          to="/strategies" 
          class="flex items-center px-3 py-2 rounded-md text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
          active-class="bg-accent text-accent-foreground"
        >
          Strategies
        </RouterLink>
      </nav>
      
      <div class="p-4 border-t text-xs text-muted-foreground">
        Z-Trade Base Node v2
      </div>
    </aside>

    <!-- Main Content -->
    <main class="flex-1 flex flex-col overflow-hidden">
      <!-- Topbar -->
      <header class="h-14 border-b bg-card/50 backdrop-blur flex items-center px-6 justify-between shrink-0">
        <div class="font-medium text-sm text-muted-foreground">
          <!-- breadcrumbs or page title will go here -->
          Admin Console
        </div>
        <div class="flex items-center gap-4">
          <!-- status logic -->
          <div class="flex items-center gap-2 text-sm">
            <span class="relative flex h-2 w-2">
              <span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-green-400 opacity-75"></span>
              <span class="relative inline-flex rounded-full h-2 w-2 bg-green-500"></span>
            </span>
            Connected
          </div>
        </div>
      </header>

      <!-- Scrollable Content View -->
      <div class="flex-1 overflow-y-auto p-6">
        <RouterView />
      </div>
    </main>
  </div>
</template>
