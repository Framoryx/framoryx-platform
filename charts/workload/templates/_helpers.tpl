{{- define "workload.name" -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "workload.selector" -}}
app.kubernetes.io/name: {{ .Values.application.name | quote }}
app.kubernetes.io/instance: {{ .Release.Name | quote }}
{{- end -}}

{{- define "workload.labels" -}}
{{ include "workload.selector" . }}
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
{{- end -}}

{{- define "workload.serviceAccount" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "workload.name" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "workload.validate" -}}
{{- if ne .Release.Namespace .Values.deployment.namespace -}}
{{- fail "O namespace da instalação deve corresponder a deployment.namespace." -}}
{{- end -}}
{{- if ne .Values.template.version .Chart.Version -}}
{{- fail "A versão do chart deve corresponder a template.version." -}}
{{- end -}}
{{- if and .Values.route.enabled (not .Values.service.enabled) -}}
{{- fail "route.enabled exige service.enabled." -}}
{{- end -}}
{{- if and .Values.hpa.enabled (gt (int .Values.hpa.minReplicas) (int .Values.hpa.maxReplicas)) -}}
{{- fail "hpa.minReplicas deve ser menor ou igual a hpa.maxReplicas." -}}
{{- end -}}
{{- $names := dict "scratch" true -}}
{{- $paths := dict .Values.scratch.mountPath true -}}
{{- range .Values.secretMounts -}}
{{- if hasKey $names .name -}}{{- fail "Os nomes de secretMounts devem ser únicos e diferentes de scratch." -}}{{- end -}}
{{- if hasKey $paths .mountPath -}}{{- fail "Os caminhos de montagem devem ser únicos." -}}{{- end -}}
{{- $_ := set $names .name true -}}
{{- $_ := set $paths .mountPath true -}}
{{- end -}}
{{- end -}}
