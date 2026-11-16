import { Component, OnInit, signal } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { FormsModule } from '@angular/forms';
import { DatePipe } from '@angular/common';
import { HttpClient, HttpErrorResponse, provideHttpClient, withInterceptors } from '@angular/common/http';

interface Project { id: string; name: string; repository: string; baseCommit: string }
interface Task { taskId: string; runId: string; description: string; status: string; createdAt: string }
interface PlanContent {
  source: string; userStory: string; acceptanceCriteria: string[]; assumptions: string[];
  proposedFiles: string[]; proposedTests: string[]; risks: string[]; executionBudget: string;
}
interface Plan {
  runId: string; version: number; artifactHash: string; status: string;
  baseCommit: string; content: PlanContent;
}
interface Preview {
  runId: string; planVersion: number; planHash: string; baseCommit: string;
  diff: string; diffHash: string; source: string; executionApproval: 'Approved' | 'Rejected' | null;
}

@Component({
  selector: 'app-root', standalone: true, imports: [FormsModule, DatePipe],
  template: `
  <header><a href="/" class="brand">F<span>FormationAI</span></a><span class="phase">PLANNING WORKSPACE</span>
    @if (signedIn()) { <button class="link" type="button" (click)="logout()">Sign out</button> }</header>
  <main>
    @if (checkingSession()) { <p role="status">Checking your session…</p> }
    @else if (!signedIn()) {
      <section class="card login"><h1>Sign in</h1>
        <p class="muted">Use the local workspace password configured by the project owner.</p>
        <form (ngSubmit)="login()">
          <label for="password">Workspace password</label>
          <input id="password" name="password" type="password" autocomplete="current-password" [(ngModel)]="password" required>
          <div class="actions"><button type="submit" [disabled]="authBusy() || !password">Sign in</button></div>
        </form>
        @if (authError()) { <p role="alert" class="error">{{authError()}}</p> }
      </section>
    } @else {
    <section class="intro"><p class="eyebrow">YOUR ENGINEERING WORKSPACE</p>
      <h1>Start with a clear task.</h1>
      <p>Capture a request, review a plan, and explore a safe fixture change preview.</p>
    </section>
    <div class="layout">
      <section class="card">
        <h2>New development task</h2><p class="muted">Describe the outcome and how you'll know it works.</p>
        <form (ngSubmit)="submit()">
          <label for="project">Repository</label>
          <select id="project" name="project" [(ngModel)]="projectId" required [disabled]="loading()">
            @for (p of projects(); track p.id) { <option [value]="p.id">{{p.name}} · {{p.repository}}</option> }
          </select>
          <label for="description">What should change?</label>
          <textarea id="description" name="description" [(ngModel)]="description" minlength="10" maxlength="4000" rows="7" required
            placeholder="Add a health endpoint returning a documented status response, with a passing test."></textarea>
          <div class="form-footer"><small>{{description.length}} / 4000 characters</small>
            <button type="submit" [disabled]="saving() || loading() || !projectId || description.trim().length < 10">
              {{saving() ? 'Planning…' : 'Create plan →'}}
            </button>
          </div>
        </form>
        <p class="notice"><strong>Local workspace only.</strong> If OpenAI is configured, your task and public fixture
          are sent to OpenAI. Do not submit sensitive content. Approval does not run code.</p>
        @if (message()) { <p role="status" class="success">{{message()}}</p> }
        @if (error()) { <p role="alert" class="error">{{error()}}</p> }
      </section>
      <aside><div class="card compact"><p class="eyebrow">THE WORKFLOW</p>
        <ol><li class="active">Submit a requirement <span>Available now</span></li>
          <li class="active">Review a plan <span>Available now</span></li>
          <li class="active">Preview a fixture change <span>Separate approval required to run the fixed demo</span></li>
          <li>Implement, test & review <span>Not yet enabled</span></li>
          <li>Approve a pull request <span>Not yet enabled</span></li></ol>
      </div><p class="aside-note">One fixture repository.<br>Review before execution.</p></aside>
    </div>
    <section class="history"><div class="section-title"><h2>Saved tasks</h2>
      <button class="link" type="button" (click)="load()">Refresh</button></div>
      @if (loading()) { <p class="muted" role="status">Connecting to your workspace…</p> }
      @else if (tasks().length === 0 && !error()) { <div class="empty">Your first task starts here. Create a plan above.</div> }
      @for (t of tasks(); track t.taskId) {
        <article class="task"><div><h3>{{t.description}}</h3>
          <p>{{t.createdAt | date:'medium'}} · Run {{t.runId}}</p>
          <button class="link" type="button" (click)="showPlan(t.runId)">Review plan →</button></div>
          <span class="badge">{{statusLabel(t.status)}}</span></article>
      }
    </section>
    @if (selectedRun()) {
      <section class="history card plan" aria-labelledby="plan-heading">
        <div class="section-title"><div><p class="eyebrow">PLAN REVIEW</p><h2 id="plan-heading">Review the proposed approach</h2></div>
          <button class="link" type="button" (click)="closePlan()">Close</button></div>
        @if (planLoading()) { <p role="status" class="muted">Loading plan…</p> }
        @if (planError()) { <p role="alert" class="error">{{planError()}}</p> }
        @if (plan(); as p) {
          @if (p.content.source === 'deterministic-mock') {
            <p class="notice">This is a mock template, not repository analysis. A decision will not run code.</p>
          } @else {
            <p class="notice">This plan was generated by OpenAI using the pinned fixture. Review it carefully; a decision will not run code.</p>
          }
          <div class="plan-meta"><span>Version {{p.version}}</span><span>{{statusLabel(p.status)}}</span></div>
          <h3>Request</h3><p class="plan-text">{{p.content.userStory}}</p>
          <h3>Suggested acceptance criteria</h3><ul>@for (item of p.content.acceptanceCriteria; track $index) { <li>{{item}}</li> }</ul>
          <h3>Assumptions</h3><ul>@for (item of p.content.assumptions; track $index) { <li>{{item}}</li> }</ul>
          <h3>Proposed files</h3><ul>@for (item of p.content.proposedFiles; track $index) { <li>{{item}}</li> }</ul>
          <h3>Proposed tests</h3><ul>@for (item of p.content.proposedTests; track $index) { <li>{{item}}</li> }</ul>
          <h3>Risks and budget</h3><ul>@for (item of p.content.risks; track $index) { <li>{{item}}</li> }</ul>
          <p class="plan-text">{{p.content.executionBudget}}</p>
          <p class="detail">Pinned commit <code>{{p.baseCommit}}</code><br>Plan SHA-256 <code>{{p.artifactHash}}</code></p>
          @if (p.status === 'AwaitingPlanApproval') {
            <div class="actions"><button type="button" [disabled]="deciding()" (click)="decide(true)">Approve plan</button>
              <button type="button" class="secondary" [disabled]="deciding()" (click)="decide(false)">Reject plan</button></div>
          } @else if (p.status === 'PlanApproved') {
            <section aria-labelledby="preview-heading">
              <h3 id="preview-heading">Fixture change preview</h3>
              <p class="notice">This fixed example adds a health route and test to the bundled fixture.
                It is not generated from your task or plan and may not satisfy either. Plan approval alone does not authorize running it.</p>
              @if (previewLoading()) { <p class="muted" role="status">Loading preview…</p> }
              @if (previewError()) { <p role="alert" class="error">{{previewError()}}</p> }
              @if (preview(); as change) {
                <p class="detail">Pinned commit <code>{{change.baseCommit}}</code><br>
                  Approved plan SHA-256 <code>{{change.planHash}}</code><br>
                  Diff SHA-256 <code>{{change.diffHash}}</code></p>
                <pre class="diff" aria-label="Proposed fixture diff"><code>{{change.diff}}</code></pre>
                @if (change.executionApproval === 'Approved') {
                  <p class="notice">This exact preview is approved for the local fixture demonstration. The API does not start it automatically.</p>
                } @else if (change.executionApproval === 'Rejected') {
                  <p class="notice">Execution of this exact preview was rejected. It cannot be run with the current approval.</p>
                } @else {
                  <p class="notice">Review the diff and its hash. A separate approval authorizes only this fixed preview and its fixture tests.</p>
                  <div class="actions">
                    <button type="button" [disabled]="previewDecisionBusy()" (click)="decidePreview(true)">
                      {{previewDecisionBusy() ? 'Recording…' : 'Approve exact preview'}}</button>
                    <button type="button" class="secondary" [disabled]="previewDecisionBusy()" (click)="decidePreview(false)">
                      Reject preview</button>
                  </div>
                }
              } @else if (!previewLoading()) {
                <div class="actions"><button type="button" [disabled]="previewBusy()" (click)="createPreview()">
                  {{previewBusy() ? 'Creating preview…' : 'Create example preview'}}</button></div>
              }
            </section>
          } @else { <p class="notice">Decision recorded. Rejected plans cannot create a preview.</p> }
        }
      </section>
    }
    }
  </main><footer>FORMATIONAI <span>Local planning workspace · v0.4</span></footer>`
})
class App implements OnInit {
  projects = signal<Project[]>([]); tasks = signal<Task[]>([]); loading = signal(true);
  saving = signal(false); deciding = signal(false); error = signal(''); message = signal('');
  selectedRun = signal(''); plan = signal<Plan | null>(null); planLoading = signal(false); planError = signal('');
  preview = signal<Preview | null>(null); previewLoading = signal(false); previewBusy = signal(false);
  previewDecisionBusy = signal(false); previewError = signal('');
  signedIn = signal(false); checkingSession = signal(true); authBusy = signal(false); authError = signal(''); password = '';
  projectId = ''; description = '';
  constructor(private http: HttpClient) {}
  ngOnInit() {
    this.http.get('/api/session').subscribe({
      next: () => { this.signedIn.set(true); this.checkingSession.set(false); this.load(); },
      error: (e: HttpErrorResponse) => { this.checkingSession.set(false); if (e.status !== 401) this.authError.set('Cannot reach the workspace. Check the API.'); }
    });
  }
  login() {
    if (this.authBusy() || !this.password) return;
    this.authBusy.set(true); this.authError.set('');
    this.http.post('/api/session', {password: this.password}).subscribe({
      next: () => { this.password = ''; this.authBusy.set(false); this.signedIn.set(true); this.load(); },
      error: (e: HttpErrorResponse) => { this.password = ''; this.authBusy.set(false); this.authError.set(e.status === 401 ? 'Incorrect password.' : e.status === 429 ? 'Too many attempts. Try again later.' : 'Unable to sign in. Check the workspace connection.'); }
    });
  }
  logout() {
    this.http.delete('/api/session').subscribe({
      next: () => { this.signedIn.set(false); this.tasks.set([]); this.projects.set([]); this.closePlan(); this.message.set(''); this.error.set(''); },
      error: () => this.authError.set('Could not sign out. Try again.')
    });
  }
  load() {
    this.loading.set(true); this.error.set('');
    this.http.get<Project[]>('/api/projects').subscribe({
      next: p => {
        this.projects.set(p);
        if (!p.some(project => project.id === this.projectId)) this.projectId = p[0]?.id ?? '';
        this.http.get<Task[]>('/api/tasks').subscribe({
          next: t => { this.tasks.set(t); this.loading.set(false); },
          error: e => this.connectionError(e)
        });
      }, error: e => this.connectionError(e)
    });
  }
  sessionExpired(e: HttpErrorResponse): boolean {
    if (e.status !== 401) return false;
    this.signedIn.set(false); this.tasks.set([]); this.projects.set([]); this.closePlan();
    this.authError.set('Your session expired. Sign in again.');
    return true;
  }
  connectionError(e: HttpErrorResponse) {
    this.loading.set(false);
    if (!this.sessionExpired(e)) this.error.set('Could not connect to the workspace. Check that the API and database are running.');
  }
  submit() {
    if (this.saving() || !this.projectId || this.description.trim().length < 10 || this.description.trim().length > 4000) return;
    this.saving.set(true); this.error.set(''); this.message.set('');
    this.http.post<{runId: string}>('/api/tasks', {projectId: this.projectId, description: this.description.trim()}).subscribe({
      next: r => { this.saving.set(false); this.description = ''; this.message.set('Task and plan saved.'); this.load(); this.showPlan(r.runId); },
      error: (e: HttpErrorResponse) => { this.saving.set(false); if (!this.sessionExpired(e)) this.error.set(e.status === 400 ? 'Check the task details and try again.' : e.status === 502 ? 'Planning failed. Check the provider settings and try again.' : 'Could not save the task. Please try again.'); }
    });
  }
  showPlan(runId: string) {
    this.selectedRun.set(runId); this.plan.set(null); this.planError.set(''); this.planLoading.set(true);
    this.preview.set(null); this.previewError.set(''); this.previewLoading.set(false);
    this.http.get<Plan>('/api/runs/' + runId + '/plan').subscribe({
      next: p => { if (this.selectedRun() === runId) { this.plan.set(p); this.planLoading.set(false); if (p.status === 'PlanApproved') this.loadPreview(runId); } },
      error: (e: HttpErrorResponse) => {
        if (this.selectedRun() === runId) {
          this.planLoading.set(false);
          if (!this.sessionExpired(e)) this.planError.set(e.status === 404 ? 'This plan is not available.' : 'Could not load the plan. Try again.');
        }
      }
    });
  }
  closePlan() { this.selectedRun.set(''); this.plan.set(null); this.planError.set(''); this.preview.set(null); this.previewError.set(''); this.previewLoading.set(false); }
  loadPreview(runId: string) {
    this.previewLoading.set(true); this.previewError.set('');
    this.http.get<Preview>('/api/runs/' + runId + '/preview').subscribe({
      next: preview => { if (this.selectedRun() === runId) { this.preview.set(preview); this.previewLoading.set(false); } },
      error: (e: HttpErrorResponse) => {
        if (this.selectedRun() === runId) {
          this.previewLoading.set(false);
          if (!this.sessionExpired(e) && e.status !== 404) this.previewError.set('Could not load the preview. Reopen the plan to retry.');
        }
      }
    });
  }
  createPreview() {
    const p = this.plan();
    if (!p || p.status !== 'PlanApproved' || this.previewBusy() || this.previewLoading()) return;
    this.previewBusy.set(true); this.previewError.set('');
    this.http.post('/api/runs/' + p.runId + '/preview', {
      planVersion: p.version, artifactHash: p.artifactHash, baseCommit: p.baseCommit
    }).subscribe({
      next: () => { this.previewBusy.set(false); if (this.selectedRun() === p.runId) this.loadPreview(p.runId); },
      error: (e: HttpErrorResponse) => {
        this.previewBusy.set(false);
        if (this.selectedRun() === p.runId && !this.sessionExpired(e)) this.previewError.set(e.status === 409
          ? 'The approved plan or fixture baseline changed. Reopen the plan.' : 'Could not create the preview. Try again.');
      }
    });
  }
  decidePreview(approved: boolean) {
    const p = this.plan();
    const change = this.preview();
    if (!p || !change || p.status !== 'PlanApproved' || change.executionApproval !== null ||
        this.previewDecisionBusy()) return;
    this.previewDecisionBusy.set(true); this.previewError.set('');
    this.http.post('/api/runs/' + p.runId + '/preview-approval', {
      artifactHash: change.diffHash, baseCommit: change.baseCommit, approved
    }).subscribe({
      next: () => { this.previewDecisionBusy.set(false); if (this.selectedRun() === p.runId) this.loadPreview(p.runId); },
      error: (e: HttpErrorResponse) => {
        this.previewDecisionBusy.set(false);
        if (this.selectedRun() === p.runId && !this.sessionExpired(e)) this.previewError.set(e.status === 409
          ? 'The preview or its approval changed. Reopen the plan before deciding.' : 'Could not record the preview decision. Try again.');
      }
    });
  }
  decide(approved: boolean) {
    const p = this.plan();
    if (!p || this.deciding() || p.status !== 'AwaitingPlanApproval') return;
    this.deciding.set(true); this.planError.set('');
    this.http.post('/api/runs/' + p.runId + '/plan-approval', {
      planVersion: p.version, artifactHash: p.artifactHash, baseCommit: p.baseCommit, approved
    }).subscribe({
      next: () => { this.deciding.set(false); this.load(); if (this.selectedRun() === p.runId) this.showPlan(p.runId); },
      error: (e: HttpErrorResponse) => {
        this.deciding.set(false);
        if (this.selectedRun() === p.runId && !this.sessionExpired(e)) this.planError.set(e.status === 409
          ? 'The plan or its status changed. Reopen the plan before deciding.' : 'Could not record the decision. Try again.');
      }
    });
  }
  statusLabel(status: string) {
    return ({AwaitingPlanApproval: 'Awaiting review', PlanApproved: 'Approved', PlanRejected: 'Rejected'} as Record<string, string>)[status] ?? status;
  }
}
bootstrapApplication(App, {providers: [provideHttpClient(withInterceptors([
  (request, next) => next(request.method === 'GET' ? request : request.clone({setHeaders: {'X-FormationAI-Request': '1'}}))
]))]}).catch(console.error);
