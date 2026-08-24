package com.agent.minecraft.capability;

import org.bukkit.Bukkit;
import org.bukkit.Material;
import org.bukkit.entity.LivingEntity;
import org.bukkit.inventory.EntityEquipment;
import org.bukkit.inventory.ItemStack;
import org.junit.jupiter.api.Test;
import org.mockito.MockedStatic;

import java.util.Collections;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class EntityCapabilityTest {

    @Test
    void equipmentMapReadsSixSlots() {
        EntityCapability cap = new EntityCapability();
        LivingEntity living = mock(LivingEntity.class);
        EntityEquipment equipment = mock(EntityEquipment.class);
        when(living.getEquipment()).thenReturn(equipment);
        when(equipment.getHelmet()).thenReturn(new ItemStack(Material.DIAMOND_HELMET));
        when(equipment.getChestplate()).thenReturn(null);
        when(equipment.getLeggings()).thenReturn(new ItemStack(Material.IRON_LEGGINGS));
        when(equipment.getBoots()).thenReturn(null);
        when(equipment.getItemInMainHand()).thenReturn(new ItemStack(Material.BOW));
        when(equipment.getItemInOffHand()).thenReturn(new ItemStack(Material.AIR));

        Map<String, Object> result = cap.equipmentMap(living);

        assertEquals(6, result.size());
        assertEquals("DIAMOND_HELMET", result.get("head"));
        assertNull(result.get("chest"));
        assertEquals("IRON_LEGGINGS", result.get("legs"));
        assertNull(result.get("feet"));
        assertEquals("BOW", result.get("mainhand"));
        assertNull(result.get("offhand"));
    }

    @Test
    void getEntityDetailMissingReturnsNull() {
        try (MockedStatic<Bukkit> bukkit = mockStatic(Bukkit.class)) {
            bukkit.when(Bukkit::isPrimaryThread).thenReturn(true);
            bukkit.when(Bukkit::getWorlds).thenReturn(Collections.emptyList());

            assertNull(new EntityCapability().getEntityDetail("missing-uuid"));
        }
    }
}