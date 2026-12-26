from odoo import SUPERUSER_ID, api

# Town centres for the example places that came with the first version.
POSITIONS = {
    'loc_kathmandu': (27.7172, 85.3240), 'loc_thamel': (27.7154, 85.3123), 'loc_pokhara': (28.2096, 83.9856),
    'loc_bhaktapur': (27.6710, 85.4298), 'loc_patan': (27.6766, 85.3142), 'loc_chitwan': (27.6833, 84.4333),
    'loc_butwal': (27.7000, 83.4483), 'loc_biratnagar': (26.4525, 87.2718), 'loc_birgunj': (27.0104, 84.8770),
    'loc_dharan': (26.8125, 87.2835), 'loc_nepalgunj': (28.0500, 81.6167), 'loc_naranchowk': None,
}


def migrate(cr, version):
    """Version 2 makes places and contacts private to a company."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    shared = env['fleetops.location']
    for name, position in POSITIONS.items():
        place = env.ref('fleetops.' + name, raise_if_not_found=False)
        if place:
            place.company_id = False
            if position and not place.has_position:
                place.write({'lat': position[0], 'lng': position[1]})
            shared |= place

    # A place belongs to the company that uses it. Used by several companies: everyone gets to
    # keep using it, so it stays shared.
    cr.execute("""
        SELECT place, array_agg(DISTINCT company) FROM (
            SELECT origin_id AS place, company_id AS company FROM fleetops_shipment
            UNION SELECT destination_id, company_id FROM fleetops_shipment
            UNION SELECT origin_id, company_id FROM fleetops_shipment_request
            UNION SELECT destination_id, company_id FROM fleetops_shipment_request
            UNION SELECT s.location_id, COALESCE(sh.company_id, r.company_id) FROM fleetops_stop s
                  LEFT JOIN fleetops_shipment sh ON sh.id = s.shipment_id
                  LEFT JOIN fleetops_shipment_request r ON r.id = s.request_id
        ) AS used WHERE place IS NOT NULL AND company IS NOT NULL GROUP BY place""")
    for place_id, companies in cr.fetchall():
        place = env['fleetops.location'].browse(place_id)
        if place not in shared:
            place.company_id = companies[0] if len(companies) == 1 else False

    env['res.users'].search([('id', '!=', SUPERUSER_ID)])._fleetops_keep_contact_private()
    for company in env['fleetops.vehicle'].search([]).company_id:
        env['fleetops.proof.config']._for_company(company)
    env['fleetops.proof.config'].search([('name', '=', 'Delivery proof settings')]).write({'name': 'Settings'})
