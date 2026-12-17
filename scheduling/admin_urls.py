from django.urls import path

from . import admin_views as a

urlpatterns = [
    path("categories/", a.cat_l, name="categories_list"),
    path("categories/new/", a.cat_c, name="categories_create"),
    path("categories/<int:pk>/", a.cat_u, name="categories_edit"),
    path("services/", a.svc_l, name="services_list"),
    path("services/new/", a.svc_c, name="services_create"),
    path("services/<int:pk>/", a.svc_u, name="services_edit"),
    path("purposes/", a.pur_l, name="purposes_list"),
    path("purposes/new/", a.pur_c, name="purposes_create"),
    path("purposes/<int:pk>/", a.pur_u, name="purposes_edit"),
    path("providers/", a.prov_l, name="providers_list"),
    path("providers/new/", a.prov_c, name="providers_create"),
    path("providers/<int:pk>/", a.prov_u, name="providers_edit"),
    path("faqs/", a.faq_l, name="faqs_list"),
    path("faqs/new/", a.faq_c, name="faqs_create"),
    path("faqs/<int:pk>/", a.faq_u, name="faqs_edit"),
    path("overview/", a.overview, name="services_overview"),
    path("audit/", a.audit_trail, name="audit_trail"),
]
