# Déploiement Kubernetes — Phase 7

1. kubectl apply -f k8s/00-config-secrets.yaml
2. kubectl apply -f k8s/01-databases.yaml
3. kubectl apply -f k8s/02-microservices.yaml
4. kubectl apply -f k8s/03-gateway.yaml
5. kubectl apply -f k8s/04-hpa-networkpolicy.yaml
6. kubectl port-forward svc/api-gateway 8080:80 -n ecommerce
