package com.afternote.domain.deepthought.controller;

import com.afternote.domain.deepthought.service.DeepThoughtCategoryService;
import com.afternote.domain.deepthought.service.DeepThoughtService;
import com.afternote.global.exception.GlobalExceptionHandler;
import com.afternote.global.resolver.UserIdArgumentResolver;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.validation.beanvalidation.LocalValidatorFactoryBean;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class DeepThoughtCategoryValidationTest {
    private final DeepThoughtService thoughts = mock(DeepThoughtService.class);
    private final DeepThoughtCategoryService categories = mock(DeepThoughtCategoryService.class);
    private MockMvc mvc;

    @BeforeEach
    void setup() {
        LocalValidatorFactoryBean validator = new LocalValidatorFactoryBean();
        validator.afterPropertiesSet();
        mvc = MockMvcBuilders.standaloneSetup(new DeepThoughtController(thoughts, categories))
                .setCustomArgumentResolvers(new UserIdArgumentResolver())
                .setControllerAdvice(new GlobalExceptionHandler()).setValidator(validator).build();
    }

    @ParameterizedTest
    @CsvSource({"POST,/categories,title", "PATCH,/categories/1,title", "POST,,category", "PATCH,/1,category"})
    void overlongCategoryFailsBeforeDatabaseAccess(String method, String suffix, String field) throws Exception {
        String body = field.equals("title") ? "{\"title\":\"12345678901\"}"
                : "{\"title\":\"valid\",\"content\":\"valid\",\"isDraft\":true,\"category\":\"12345678901\"}";
        mvc.perform(request(org.springframework.http.HttpMethod.valueOf(method),
                        "/api/v1/deep-thought" + (suffix == null ? "" : suffix))
                        .requestAttr(UserIdArgumentResolver.USER_ID_ATTRIBUTE, 1L)
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value(1400));
        verifyNoInteractions(thoughts, categories);
    }

    @ParameterizedTest
    @CsvSource({"POST,/categories,title", "PATCH,/categories/1,title", "POST,,category", "PATCH,/1,category"})
    void tenCharacterBoundaryRemainsValid(String method, String suffix, String field) throws Exception {
        String body = field.equals("title") ? "{\"title\":\"1234567890\"}"
                : "{\"title\":\"valid\",\"content\":\"valid\",\"isDraft\":true,\"category\":\"1234567890\"}";
        mvc.perform(request(org.springframework.http.HttpMethod.valueOf(method),
                        "/api/v1/deep-thought" + (suffix == null ? "" : suffix))
                        .requestAttr(UserIdArgumentResolver.USER_ID_ATTRIBUTE, 1L)
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk());
    }
}
